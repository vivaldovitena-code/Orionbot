from __future__ import annotations

import asyncio
import io
from typing import Any
from urllib.parse import urlparse

import discord
from discord.ext import commands

from bot.utils.panels import (
    BackToModuleButton,
    HomeButton,
    ResetButton,
    SectionConfigView,
    ToggleEnabledButton,
    build_section_panel,
)

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Sistema de Influencer",
    "description": "Controle as postagens de Instagram e TikTok enviadas pelos membros do servidor.",
}

SECTION = "config_influencer_system"
TITLE = "Sistema de Influencer"
DESCRIPTION = "Controle as postagens de Instagram e TikTok enviadas pelos membros do servidor."
DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "log_channel_id": None,       # canal de logs global
    "influencers": [],            # lista de {"channel_id", "username", "ficha_channel_id",
                                   #           "cargo_ids", "bloquear_msgs",
                                   #           "aviso_channel_id", "aviso_mensagem" (aviso de APROVACAO)}
    "max_slots": 5,
}

ENTRY_DEFAULTS: dict[str, Any] = {
    "ficha_channel_id": None,
    "cargo_ids": [],
    "bloquear_msgs": False,
    "aviso_channel_id": None,
    "aviso_mensagem": None,
    "discord_url": None,   # link fixo do Discord mostrado no post aprovado (manual ou automatico)
}

DEFAULT_AVISO_MENSAGEM = (
    "<a:b_instagram:1510304320149651767> Foto recebida! Clique no botão abaixo para preencher os dados do "
    "Instagram/TikTok, ou clique em **Pular** se não tiver."
)

# Mensagem padrao usada em "Configurar Mensagem": aviso publicado no canal
# configurado sempre que uma foto e APROVADA pelo staff. {autor} muda a cada
# aprovacao, conforme quem teve a foto aprovada.
DEFAULT_APROVACAO_MENSAGEM = (
    "✅ {autor} teve uma foto aprovada para {username}!"
)

# Extensoes aceites como foto/video
_MEDIA_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp",
    ".mp4", ".mov", ".avi", ".mkv", ".webm", ".wmv", ".flv",
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False

    # Migracao: versoes antigas guardavam a lista em "instagrams"
    if "influencers" not in section and "instagrams" in section:
        section["influencers"] = section.pop("instagrams")
        changed = True

    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = value
            changed = True

    for entry in section.get("influencers", []):
        for key, value in ENTRY_DEFAULTS.items():
            if key not in entry:
                entry[key] = value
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


def _is_valid_http_url(url: str | None) -> bool:
    """Verifica se a URL e valida o suficiente para um botao de link do Discord."""
    if not url:
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return (
        parsed.scheme in ("http", "https")
        and bool(parsed.netloc)
        and "." in parsed.netloc
        and " " not in url
    )


def _coerce_social_url(valor: str, platform: str) -> str | None:
    """
    Aceita tanto um link completo (https://instagram.com/user) quanto apenas
    um @handle ou nome de usuario (ex: '@fulano', 'fulano'), e devolve sempre
    uma URL valida para o botao, ou None se nao for possivel montar uma
    (nunca devolve uma URL mal formada, que faria o Discord recusar o post
    inteiro).
    """
    valor = (valor or "").strip()
    if not valor:
        return None

    # Ja parece uma URL completa com esquema
    if valor.startswith("http://") or valor.startswith("https://"):
        return valor if _is_valid_http_url(valor) else None

    primeiro_segmento = valor.split("/")[0]

    # Contem um dominio mas sem esquema (ex: "instagram.com/user")
    if "." in primeiro_segmento and " " not in valor:
        candidato = "https://" + valor
        return candidato if _is_valid_http_url(candidato) else None

    # Handle simples (com ou sem @, sem espacos, sem dominio)
    handle = valor.lstrip("@").strip().split("/")[0].split(" ")[0]
    if not handle:
        return None

    if platform == "instagram":
        candidato = f"https://www.instagram.com/{handle}/"
    else:  # tiktok
        candidato = f"https://www.tiktok.com/@{handle}"

    return candidato if _is_valid_http_url(candidato) else None


def _embed_msg(texto: str, *, title: str | None = None, color: int = 0xFFFFFF) -> discord.Embed:
    """Constroi um embed simples para qualquer mensagem de texto do bot.
    Usado para que NENHUMA resposta do bot va como texto puro (`content`)."""
    embed = discord.Embed(description=texto, color=color)
    if title:
        embed.title = title
    return embed


_SOCIAL_DOMAINS = {
    "instagram": ("instagram.com",),
    "tiktok": ("tiktok.com",),
}
_SOCIAL_NOMES = {"instagram": "Instagram", "tiktok": "TikTok"}


def _validate_social_url(valor: str, platform: str) -> tuple[str | None, str | None]:
    """
    Valida e normaliza um link de rede social enviado pelo autor.

    Retorna (url, erro):
    - Campo vazio -> (None, None): o utilizador esta a pular esse campo.
    - Link valido do dominio certo -> (url, None).
    - Link invalido OU de outro site que nao o esperado -> (None, mensagem_erro),
      pedindo para o utilizador colocar a URL valida da conta dele naquele app.
    """
    bruto = (valor or "").strip()
    if not bruto:
        return None, None

    nome_app = _SOCIAL_NOMES[platform]
    dominios = _SOCIAL_DOMAINS[platform]

    url = _coerce_social_url(bruto, platform)
    if not url or not _is_valid_http_url(url):
        return None, (
            f"O link que enviaste para o **{nome_app}** não é válido. Envia a URL "
            f"completa do teu perfil (ex: https://www.{dominios[0]}/seuperfil) ou "
            "apenas o teu @usuário."
        )

    host = (urlparse(url).netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    pertence_ao_app = any(host == d or host.endswith("." + d) for d in dominios)
    if not pertence_ao_app:
        return None, (
            f"Esse link não é do **{nome_app}**. Coloca apenas URLs válidas das tuas "
            f"contas no {nome_app} (ex: https://www.{dominios[0]}/seuperfil)."
        )

    return url, None


def _formatar_aviso(template: str | None, autor: discord.abc.User, username: str) -> str:
    texto = template or DEFAULT_AVISO_MENSAGEM
    texto = texto.replace("{autor}", autor.mention)
    texto = texto.replace("{username}", f"@{username}")
    return texto


async def _resolver_discord_url(bot: Any, guild: discord.Guild, entry: dict) -> str | None:
    """
    Resolve o link do Discord mostrado no post aprovado, nesta ordem:
    1. Link definido manualmente pelo admin (botao 'Link do Discord').
    2. Vanity URL do servidor (se o servidor tiver uma).
    3. Um convite permanente criado no canal do influencer, que fica em
       cache na propria config para nao criar um novo a cada aprovacao.
    """
    manual = entry.get("discord_url")
    if manual and _is_valid_http_url(manual):
        return manual

    vanity_code = getattr(guild, "vanity_url_code", None)
    if vanity_code:
        return f"https://discord.gg/{vanity_code}"

    canal_origem = guild.get_channel(entry.get("channel_id"))
    if canal_origem is None:
        return None

    try:
        invite = await canal_origem.create_invite(
            max_age=0, max_uses=0, unique=False,
            reason="Link do Discord exibido nos posts de influencer aprovados",
        )
    except (discord.Forbidden, discord.HTTPException):
        return None

    entry["discord_url"] = invite.url
    bot.save_guild_config()
    return invite.url


# ---------------------------------------------------------------------------
# View do post aprovado — Components V2
# ---------------------------------------------------------------------------


class PostAprovadoInfluencer(discord.ui.LayoutView):
    """
    Layout Components V2 exibido no canal do influencer depois da aprovacao.
    O link do Discord e sempre mostrado (resolvido automaticamente ou
    definido manualmente pelo admin); os links de Instagram e TikTok ficam
    predefinidos, preenchidos pelo proprio autor no modal antes da revisao,
    e so aparecem se ele os informou. Curtir e comentar continuam interativos.
    """

    def __init__(
        self,
        filename: str,
        author_id: int,
        author_name: str,
        author_avatar_url: str,
        guild_id: int,
        username: str,
        curtidas: int = 0,
        instagram_url: str | None = None,
        tiktok_url: str | None = None,
        discord_url: str | None = None,
        bot: Any = None,
    ):
        super().__init__(timeout=None)

        self.filename = filename
        self.author_id = author_id
        self.author_name = author_name
        self.author_avatar_url = author_avatar_url
        self.guild_id = guild_id
        self.username = username
        # Validacao defensiva: nunca deixar uma URL mal formada chegar a um
        # botao de link, pois isso faz o Discord recusar a mensagem inteira.
        instagram_url = instagram_url if _is_valid_http_url(instagram_url) else None
        tiktok_url = tiktok_url if _is_valid_http_url(tiktok_url) else None
        discord_url = discord_url if _is_valid_http_url(discord_url) else None

        self.instagram_url = instagram_url
        self.tiktok_url = tiktok_url
        self.discord_url = discord_url
        self._bot = bot

        self._curtidas_locais: set[int] = set()
        self._comentarios_locais: list[dict] = []

        # --- LINHA 1: Curtir, Discord, Instagram, TikTok ---
        label_like = str(curtidas) if curtidas > 0 else "Curtir"
        btn_like = discord.ui.Button(
            label=label_like,
            emoji=discord.PartialEmoji.from_str("<:White_Heart:1524216283317539096>"),
            style=discord.ButtonStyle.secondary,
            custom_id=f"infl_like_{author_id}_{username}",
        )
        btn_like.callback = self._cb_like

        linha_1 = [btn_like]

        # Discord — sempre presente quando ha um link resolvido
        if discord_url:
            linha_1.append(
                discord.ui.Button(
                    label="Discord",
                    emoji="<:Discord_Logo:1524210212892971158>",
                    style=discord.ButtonStyle.link,
                    url=discord_url,
                )
            )

        # Instagram — so aparece se o autor preencheu no modal
        if instagram_url:
            linha_1.append(
                discord.ui.Button(
                    label="Instagram",
                    emoji=discord.PartialEmoji.from_str("<a:5102instagramemoji:1516194289078505654>"),
                    style=discord.ButtonStyle.link,
                    url=instagram_url,
                )
            )

        # TikTok — so aparece se o autor preencheu no modal
        if tiktok_url:
            linha_1.append(
                discord.ui.Button(
                    label="Tiktok",
                    emoji="<:Tiktokiconwhite:1524197473961115678>",
                    style=discord.ButtonStyle.link,
                    url=tiktok_url,
                )
            )

        action_row_1 = discord.ui.ActionRow(*linha_1)

        # --- LINHA 2: Comentar, Menu ---
        btn_comment = discord.ui.Button(
            emoji=discord.PartialEmoji.from_str("<:8msg:1516194359568240760>"),
            style=discord.ButtonStyle.secondary,
            custom_id=f"infl_comment_{author_id}_{username}",
        )
        btn_comment.callback = self._cb_comment

        btn_menu = discord.ui.Button(
            label="⫶☰",
            style=discord.ButtonStyle.secondary,
            custom_id=f"infl_menu_{author_id}_{username}",
        )
        btn_menu.callback = self._cb_menu

        action_row_2 = discord.ui.ActionRow(btn_comment, btn_menu)

        # --- LAYOUT ---
        separator_top = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)

        section_header = discord.ui.Section(
            discord.ui.TextDisplay(f"> influencer <@{author_id}>"),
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
            action_row_1,
            action_row_2,
            separator_bottom,
            accent_color=0x2b2d31,
        )
        self.add_item(container)

    # ----------------------------------------
    # CALLBACK: CURTIR
    # ----------------------------------------
    async def _cb_like(self, interaction: discord.Interaction) -> None:
        nova_curtida = interaction.user.id not in self._curtidas_locais

        if nova_curtida:
            self._curtidas_locais.add(interaction.user.id)
        else:
            self._curtidas_locais.discard(interaction.user.id)

        total = len(self._curtidas_locais)

        nova_view = PostAprovadoInfluencer(
            filename=self.filename,
            author_id=self.author_id,
            author_name=self.author_name,
            author_avatar_url=self.author_avatar_url,
            guild_id=self.guild_id,
            username=self.username,
            curtidas=total,
            instagram_url=self.instagram_url,
            tiktok_url=self.tiktok_url,
            discord_url=self.discord_url,
            bot=self._bot,
        )
        nova_view._curtidas_locais = self._curtidas_locais
        nova_view._comentarios_locais = self._comentarios_locais

        await interaction.response.edit_message(view=nova_view)

        if nova_curtida and interaction.guild:
            asyncio.create_task(
                _enviar_dm_curtida(
                    autor_id=self.author_id,
                    guild=interaction.guild,
                    quem_curtiu=interaction.user,
                )
            )

    # ----------------------------------------
    # CALLBACK: COMENTAR
    # ----------------------------------------
    async def _cb_comment(self, interaction: discord.Interaction) -> None:
        modal = _ModalComentario(
            autor_id=self.author_id,
            guild_id=self.guild_id,
            quem_comentou=interaction.user,
            view_ref=self,
        )
        await interaction.response.send_modal(modal)

    # ----------------------------------------
    # CALLBACK: MENU (so o dono ve)
    # ----------------------------------------
    async def _cb_menu(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=_embed_msg("Só o dono desta publicação pode ver este menu."),
                ephemeral=True,
            )
            return

        menu_view = _MenuPost(
            curtidas=self._curtidas_locais,
            comentarios=self._comentarios_locais,
        )
        await interaction.response.send_message(view=menu_view, ephemeral=True)


# ---------------------------------------------------------------------------
# DM de notificacao de curtida (Components V2)
# ---------------------------------------------------------------------------


class _NotificacaoCurtida(discord.ui.LayoutView):
    def __init__(self, quem_curtiu: discord.Member | discord.User) -> None:
        super().__init__(timeout=None)

        separator_top = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)
        section = discord.ui.Section(
            discord.ui.TextDisplay("Nova curtida no seu post"),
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


async def _enviar_dm_curtida(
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
        await dm.send(view=_NotificacaoCurtida(quem_curtiu))
    except (discord.Forbidden, discord.HTTPException):
        pass


# ---------------------------------------------------------------------------
# DM de notificacao de comentario (Components V2)
# ---------------------------------------------------------------------------


class _NotificacaoComentario(discord.ui.LayoutView):
    def __init__(self, quem_comentou: discord.Member | discord.User, texto: str) -> None:
        super().__init__(timeout=None)

        separator_top = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)
        section = discord.ui.Section(
            discord.ui.TextDisplay("Novo comentário no seu post"),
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


async def _enviar_dm_comentario(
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
        await dm.send(view=_NotificacaoComentario(quem_comentou, texto))
    except (discord.Forbidden, discord.HTTPException):
        pass


# ---------------------------------------------------------------------------
# Modal de comentario
# ---------------------------------------------------------------------------


class _ModalComentario(discord.ui.Modal, title="Escreva seu comentário"):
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
        view_ref: PostAprovadoInfluencer,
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
                _enviar_dm_comentario(
                    autor_id=self.autor_id,
                    guild=guild,
                    quem_comentou=self.quem_comentou,
                    texto=self.comentario.value,
                )
            )


# ---------------------------------------------------------------------------
# Menu ephemeral (Components V2)
# ---------------------------------------------------------------------------


class _MenuPost(discord.ui.LayoutView):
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


def _build_main_embed(guild: discord.Guild, bot: Any) -> discord.Embed:
    cfg = _cfg(bot, guild.id)
    enabled: bool = cfg.get("enabled", False)
    influencers: list[dict] = cfg.get("influencers", [])
    max_slots: int = cfg.get("max_slots", 5)
    log_channel_id = cfg.get("log_channel_id")
    log_ch = guild.get_channel(log_channel_id) if log_channel_id else None

    embed = discord.Embed(
        title=TITLE,
        description=DESCRIPTION,
        color=0xFFFFFF,
    )
    # Canto superior direito: mini icon do servidor (thumbnail)
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    # Nome completo do servidor junto do mini icon, no topo do embed
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )

    # Conteudo central: status em tempo real do sistema
    status_str = "<a:38899greenloading:1513667812088873073> (Ativado)" if enabled else "<a:31830redloading:1513667612230418494> (Desativado)"
    linhas_status = [
        f"Status: **{status_str}**",
        f"Influencers criados: **{len(influencers)}/{max_slots}**",
        f"Canal de Logs: {log_ch.mention if log_ch else 'N/A'}",
    ]
    embed.add_field(name=" Atualizações", value="\n".join(linhas_status), inline=False)

    if influencers:
        linhas_influencers = []
        for entry in influencers:
            ch = guild.get_channel(entry.get("channel_id", 0))
            ch_mention = ch.mention if ch else f"<#{entry.get('channel_id', '?')}>"
            bloquear = entry.get("bloquear_msgs", False)
            linhas_influencers.append(
                f"\u2022 **@{entry.get('username', '?')}** \u2014 {ch_mention} "
                f"({'bloqueio ativo' if bloquear else 'bloqueio inativo'})"
            )
        embed.add_field(name="Influencers", value="\n".join(linhas_influencers), inline=False)

    embed.set_footer(
        text=f"{guild.name} \u2022 {discord.utils.utcnow().strftime('%d/%m/%Y')}"
    )
    return embed


def _build_lista_influencers_embed(guild: discord.Guild, bot: Any) -> discord.Embed:
    """Embed do painel Gerenciar Influencer — lista de influencers."""
    cfg = _cfg(bot, guild.id)
    influencers: list[dict] = cfg.get("influencers", [])
    max_slots: int = cfg.get("max_slots", 5)
    slots_restantes = max(0, max_slots - len(influencers))

    embed = discord.Embed(
        title=f"{guild.name} \u2014 Gerenciar Influencer",
        description=(
            "Selecione um influencer no menu abaixo para acessar suas configuracoes.\n"
            "Voce pode editar canais, cargos, mensagens e muito mais."
        ),
        color=0xFFFFFF,
    )
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.add_field(name="Influencers configurados", value=str(len(influencers)), inline=True)
    embed.add_field(name="Slots disponiveis", value=f"{slots_restantes} restante(s)", inline=True)

    if influencers:
        linhas = []
        for entry in influencers:
            ch = guild.get_channel(entry.get("channel_id", 0))
            ch_mention = ch.mention if ch else f"<#{entry.get('channel_id', '?')}>"
            linhas.append(f"**@{entry['username']}** \u2014 {ch_mention}")
        embed.add_field(name="Influencers", value="\n".join(linhas), inline=False)

    embed.set_footer(
        text=f"{guild.name} \u2022 Selecione um influencer para continuar \u2022 Hoje"
    )
    return embed


def _build_influencer_detail_embed(guild: discord.Guild, bot: Any, idx: int) -> discord.Embed:
    """Embed de detalhe de um influencer especifico."""
    cfg = _cfg(bot, guild.id)
    influencers: list[dict] = cfg.get("influencers", [])
    entry = influencers[idx]

    username = entry.get("username", "?")
    channel_id = entry.get("channel_id")
    ficha_channel_id = entry.get("ficha_channel_id")
    log_channel_id = cfg.get("log_channel_id")
    cargo_ids: list[int] = entry.get("cargo_ids", [])
    bloquear = entry.get("bloquear_msgs", False)
    aviso_channel_id = entry.get("aviso_channel_id")
    aviso_mensagem = entry.get("aviso_mensagem")
    discord_url = entry.get("discord_url")

    ch_canal = guild.get_channel(channel_id) if channel_id else None
    ch_ficha = guild.get_channel(ficha_channel_id) if ficha_channel_id else None
    ch_logs = guild.get_channel(log_channel_id) if log_channel_id else None
    ch_aviso = guild.get_channel(aviso_channel_id) if aviso_channel_id else None

    cargos_str = (
        " ".join(f"<@&{rid}>" for rid in cargo_ids) if cargo_ids else "N/A"
    )

    embed = discord.Embed(
        title=f"{guild.name} \u2014 Gerenciando Influencer",
        color=0xFFFFFF,
    )
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )

    embed.add_field(name="\u200b", value=f"**@{username}**", inline=False)

    info_lines = [
        f"Canal do Influencer: {ch_canal.mention if ch_canal else 'N/A'}",
        f"Canal Ficha: {ch_ficha.mention if ch_ficha else 'N/A'}",
        f"Canal Logs (global): {ch_logs.mention if ch_logs else 'N/A'}",
        f"Canal de Aprovações: {ch_aviso.mention if ch_aviso else 'N/A (nenhum aviso e enviado)'}",
        f"Cargos Responsaveis: {cargos_str}",
    ]
    embed.add_field(name="Informacoes", value="\n".join(info_lines), inline=False)

    config_lines = [
        f"Bloquear mensagens: {'sim' if bloquear else 'nao'}",
        f"Mensagem de aprovação configurada: {'sim' if aviso_mensagem else 'nao (usa a padrao)'}",
        f"Link do Discord: {discord_url if discord_url else 'automatico (gerado ao aprovar)'}",
    ]
    embed.add_field(name="Configuracoes", value="\n".join(config_lines), inline=False)

    obs_lines = [
        "Canal Ficha: canal onde as fotos vao ser enviadas para revisao para serem aprovadas.",
        "Cargos Responsaveis: cargos que poderao visualizar e revisar as fotos em tempo real podendo aceitar ou negar.",
        "Bloquear Mensagens: o bot so aceita foto ou video; qualquer outra coisa e apagada automaticamente.",
        "Configurar Mensagem: define um canal e um texto (com {autor} e {username}) publicados sempre que "
        "o staff APROVAR uma foto deste influencer. {autor} muda a cada aprovacao, conforme quem teve a "
        "foto aprovada. Se nenhum canal for definido, nenhum aviso de aprovacao e enviado (o aviso para "
        "preencher Instagram/TikTok, esse sim, e sempre enviado por DM, independente desta configuracao).",
        "Link do Discord: botao fixo mostrado nos posts aprovados. Se nao definires um, "
        "o bot tenta usar a vanity URL do servidor ou cria um convite automatico.",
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
    return _build_main_embed(guild, bot)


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
            placeholder="Canal de Logs (global — todos os influencers)",
            channel_types=[discord.ChannelType.text],
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return
        ch = self.values[0]
        cfg = _cfg(self.bot, interaction.guild.id)
        cfg["log_channel_id"] = ch.id
        _save(self.bot)
        await interaction.response.send_message(
            embed=_embed_msg(f"Canal de Logs definido: {ch.mention}"), ephemeral=True
        )


class _ChannelSelectFicha(discord.ui.ChannelSelect):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, idx: int) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.idx = idx
        super().__init__(
            placeholder="Canal de Ficha (somente este influencer)",
            channel_types=[discord.ChannelType.text],
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return
        ch = self.values[0]
        cfg = _cfg(self.bot, interaction.guild.id)
        influencers: list[dict] = cfg.get("influencers", [])
        if 0 <= self.idx < len(influencers):
            influencers[self.idx]["ficha_channel_id"] = ch.id
            _save(self.bot)
        await interaction.response.send_message(
            embed=_embed_msg(f"Canal de Ficha definido: {ch.mention}"), ephemeral=True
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
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return False
        return True

    def _build_embed(self, guild: discord.Guild) -> discord.Embed:
        embed = discord.Embed(
            title=f"{guild.name} \u2014 Configurar Canais",
            description=(
                "Configure os canais utilizados por este influencer.\n"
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
                "Canal **global**, compartilhado por todos os influencers do servidor.\n"
                "Apos a decisao do staff (aprovar ou reprovar), o resumo chega aqui."
            ),
            inline=False,
        )
        embed.add_field(
            name="Canal de Ficha",
            value=(
                "Canal **exclusivo** deste influencer.\n"
                "Apos o utilizador preencher os dados no modal, a foto vai para este "
                "canal para o staff rever e tomar a decisao de aprovacao ou reprovacao."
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
        embed = _build_influencer_detail_embed(interaction.guild, self.bot, self.idx)
        view = _InfluencerDetailView(self.bot, self.owner_id, self.module_slug, self.idx)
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
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return
        cfg = _cfg(self.bot, interaction.guild.id)
        influencers: list[dict] = cfg.get("influencers", [])
        if not (0 <= self.idx < len(influencers)):
            await interaction.response.defer()
            return

        cargo_ids: list[int] = influencers[self.idx].setdefault("cargo_ids", [])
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
        await interaction.response.send_message(embed=_embed_msg("\n".join(partes) or "Sem alterações."), ephemeral=True)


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
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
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
        embed = _build_influencer_detail_embed(interaction.guild, self.bot, self.idx)
        view = _InfluencerDetailView(self.bot, self.owner_id, self.module_slug, self.idx)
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
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return False
        return True

    def _get_estado(self, guild_id: int) -> bool:
        cfg = _cfg(self.bot, guild_id)
        influencers: list[dict] = cfg.get("influencers", [])
        if 0 <= self.idx < len(influencers):
            return influencers[self.idx].get("bloquear_msgs", False)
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
        influencers: list[dict] = cfg.get("influencers", [])
        if 0 <= self.idx < len(influencers):
            atual = influencers[self.idx].get("bloquear_msgs", False)
            influencers[self.idx]["bloquear_msgs"] = not atual
            _save(self.bot)
        embed = self._build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        embed = _build_influencer_detail_embed(interaction.guild, self.bot, self.idx)
        view = _InfluencerDetailView(self.bot, self.owner_id, self.module_slug, self.idx)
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
# Sub-painel: Configurar Mensagem
# ---------------------------------------------------------------------------


class _ModalConfigurarMensagem(discord.ui.Modal, title="Configurar Mensagem"):
    canal = discord.ui.TextInput(
        label="Canal de aprovações (opcional)",
        style=discord.TextStyle.short,
        placeholder="Canal onde o bot avisa sempre que uma foto for APROVADA. Vazio = nenhum aviso.",
        required=False,
        max_length=100,
    )
    mensagem = discord.ui.TextInput(
        label="Mensagem de aprovação",
        style=discord.TextStyle.long,
        placeholder="Ex: {autor} teve a foto aprovada para {username}! 🎉",
        required=False,
        max_length=1000,
    )

    def __init__(self, bot: Any, owner_id: int, module_slug: str, idx: int) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.idx = idx

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return

        ch = None
        valor_canal = self.canal.value.strip()
        if valor_canal:
            ch = _parse_channel(interaction.guild, valor_canal)
            if not ch:
                await interaction.response.send_message(
                    embed=_embed_msg(
                        "Não consegui encontrar esse canal. Tenta novamente com uma menção ou ID válido, "
                        "ou deixa o campo vazio."
                    ),
                    ephemeral=True,
                )
                return

        cfg = _cfg(self.bot, interaction.guild.id)
        influencers: list[dict] = cfg.get("influencers", [])
        if 0 <= self.idx < len(influencers):
            influencers[self.idx]["aviso_channel_id"] = ch.id if ch else None
            influencers[self.idx]["aviso_mensagem"] = self.mensagem.value.strip() or None
            _save(self.bot)

        if ch:
            texto_confirmacao = (
                f"Configurado! A partir de agora, toda vez que uma foto deste influencer for "
                f"aprovada, o aviso sera publicado em: {ch.mention}"
            )
        else:
            texto_confirmacao = (
                "Canal removido. Nenhum aviso de aprovação sera enviado a partir de agora "
                "(o texto configurado ainda fica guardado, caso definas um canal depois)."
            )
        await interaction.response.send_message(embed=_embed_msg(texto_confirmacao), ephemeral=True)


# ---------------------------------------------------------------------------
# Sub-painel: Link do Discord  (NOVO)
# ---------------------------------------------------------------------------


class _ModalLinkDiscord(discord.ui.Modal, title="Link do Discord"):
    link = discord.ui.TextInput(
        label="Link do Discord (opcional)",
        style=discord.TextStyle.short,
        placeholder="Deixa vazio para o bot gerar um automaticamente",
        required=False,
        max_length=200,
    )

    def __init__(self, bot: Any, owner_id: int, module_slug: str, idx: int) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.idx = idx

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return

        valor = self.link.value.strip()
        url: str | None = None
        if valor:
            if not valor.startswith("http://") and not valor.startswith("https://"):
                valor = "https://" + valor
            if not _is_valid_http_url(valor):
                await interaction.response.send_message(
                    embed=_embed_msg(
                        "Esse link não parece válido. Envia uma URL completa, "
                        "por exemplo `https://discord.gg/seuservidor`, ou deixa o campo vazio."
                    ),
                    ephemeral=True,
                )
                return
            url = valor

        cfg = _cfg(self.bot, interaction.guild.id)
        influencers: list[dict] = cfg.get("influencers", [])
        if 0 <= self.idx < len(influencers):
            influencers[self.idx]["discord_url"] = url
            _save(self.bot)

        if url:
            await interaction.response.send_message(
                embed=_embed_msg(f"Link do Discord definido: {url}"), ephemeral=True
            )
        else:
            await interaction.response.send_message(
                embed=_embed_msg(
                    "Link removido. O bot vai tentar gerar um automaticamente ao aprovar as fotos."
                ),
                ephemeral=True,
            )


# ---------------------------------------------------------------------------
# Painel de detalhe de um influencer especifico
# ---------------------------------------------------------------------------


class _InfluencerDetailView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, idx: int) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.idx = idx

    async def _perm_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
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

    @discord.ui.button(label="Configurar Mensagem", style=discord.ButtonStyle.primary, row=0)
    async def btn_configurar_mensagem(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        modal = _ModalConfigurarMensagem(self.bot, self.owner_id, self.module_slug, self.idx)
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="Link do Discord", style=discord.ButtonStyle.primary, row=1)
    async def btn_link_discord(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        modal = _ModalLinkDiscord(self.bot, self.owner_id, self.module_slug, self.idx)
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="Remover Influencer", style=discord.ButtonStyle.danger, row=1)
    async def btn_remover(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        cfg = _cfg(self.bot, interaction.guild.id)
        influencers: list[dict] = cfg.get("influencers", [])
        if 0 <= self.idx < len(influencers):
            removed = influencers.pop(self.idx)
            _save(self.bot)
            await interaction.response.send_message(
                embed=_embed_msg(f"Influencer **@{removed['username']}** removido."), ephemeral=True
            )
        embed = _build_lista_influencers_embed(interaction.guild, self.bot)
        view = _GerenciarInfluencerView(self.bot, self.owner_id, self.module_slug, interaction.guild)
        await interaction.edit_original_response(embed=embed, view=view)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=2)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        embed = _build_lista_influencers_embed(interaction.guild, self.bot)
        view = _GerenciarInfluencerView(self.bot, self.owner_id, self.module_slug, interaction.guild)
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
# Painel Gerenciar Influencer — lista com dropdown
# ---------------------------------------------------------------------------


class _InfluencerSelect(discord.ui.Select):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, influencers: list[dict], guild: discord.Guild) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.influencers = influencers
        self.guild = guild

        if influencers:
            options = []
            for i, entry in enumerate(influencers):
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
            options = [discord.SelectOption(label="Nenhum influencer configurado", value="none")]

        super().__init__(
            placeholder="Selecione o influencer para gerenciar",
            options=options,
            disabled=not bool(influencers),
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return
        if self.values[0] == "none":
            await interaction.response.defer()
            return
        idx = int(self.values[0])
        embed = _build_influencer_detail_embed(interaction.guild, self.bot, idx)
        view = _InfluencerDetailView(self.bot, self.owner_id, self.module_slug, idx)
        await interaction.response.edit_message(embed=embed, view=view)


class _GerenciarInfluencerView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild: discord.Guild) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug

        cfg = _cfg(bot, guild.id)
        influencers: list[dict] = cfg.get("influencers", [])
        self.add_item(_InfluencerSelect(bot, owner_id, module_slug, influencers, guild))

    async def _perm_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=2)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        embed = _build_main_embed(interaction.guild, self.bot)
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
# Fluxo Criar Influencer (conversa no chat)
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
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return
        embed = _build_main_embed(interaction.guild, self.bot)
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
        title="Criar Influencer — Passo 1/2",
        description=(
            "Em que canal queres criar o influencer?\n"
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

    # Passo 2: nome do influencer
    embed_step2 = discord.Embed(
        title="Criar Influencer — Passo 2/2",
        description=(
            f"Canal definido: {target_channel.mention}\n\n"
            "Agora envia o nome do influencer (sem o @)."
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
            embed=discord.Embed(title="Nome invalido", description="O nome do influencer nao pode estar vazio.", color=0xFFFFFF),
            view=ConfigView(bot, owner_id, module_slug),
        )
        return

    # Guardar
    cfg = _cfg(bot, guild.id)
    influencers: list[dict] = cfg.setdefault("influencers", [])
    novo_entry = {"channel_id": target_channel.id, "username": username}
    novo_entry.update({k: v for k, v in ENTRY_DEFAULTS.items()})
    influencers.append(novo_entry)
    _save(bot)

    embed_ok = discord.Embed(
        title="Influencer criado",
        description=(
            f"**@{username}** foi configurado com sucesso.\n"
            f"Canal: {target_channel.mention}\n\n"
            "Usa **Gerenciar Influencer** para configurar o canal de ficha, cargos, "
            "a mensagem de aviso e mais."
        ),
        color=0xFFFFFF,
    )
    await interaction.edit_original_response(embed=embed_ok, view=ConfigView(bot, owner_id, module_slug))


# ---------------------------------------------------------------------------
# Substitutos de "Ativar/Desativar" e "Resetar"
#
# Os botoes padrao (ToggleEnabledButton / ResetButton, vindos de
# bot/utils/panels.py) reconstroem um embed generico (so titulo + descricao),
# o que apagava o icone, o status e a lista de influencers do nosso embed
# principal. Aqui reaproveitamos a mesma logica de toggle/reset, mas
# devolvendo sempre o embed construido por _build_main_embed.
# ---------------------------------------------------------------------------


class _InfluencerToggleButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Ativar/Desativar", style=discord.ButtonStyle.primary)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return

        section = _cfg(view.bot, interaction.guild.id)
        section["enabled"] = not bool(section.get("enabled", False))
        _save(view.bot)

        embed = _build_main_embed(interaction.guild, view.bot)
        await interaction.response.edit_message(embed=embed, view=view)


class _InfluencerResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar", style=discord.ButtonStyle.danger)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return

        view.bot.update_guild_config(interaction.guild.id, view.section, dict(view.defaults))

        embed = _build_main_embed(interaction.guild, view.bot)
        await interaction.response.edit_message(embed=embed, view=view)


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
        # Substitui os botoes genericos de Ativar/Desativar e Resetar pelos
        # nossos, mantendo Voltar/Inicio como estavam. Remove e readiciona
        # na mesma ordem para preservar o layout original dos botoes.
        for item in list(self.children):
            if isinstance(item, (ToggleEnabledButton, ResetButton, BackToModuleButton, HomeButton)):
                self.remove_item(item)
        self.add_item(_InfluencerToggleButton())
        self.add_item(_InfluencerResetButton())
        self.add_item(BackToModuleButton(module_slug))
        self.add_item(HomeButton())

    async def _perm_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Gerenciar Influencer", style=discord.ButtonStyle.primary, row=1)
    async def btn_gerenciar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        embed = _build_lista_influencers_embed(interaction.guild, self.bot)
        view = _GerenciarInfluencerView(self.bot, self.owner_id, self.module_slug, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Criar Influencer", style=discord.ButtonStyle.primary, row=1)
    async def btn_criar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        asyncio.create_task(
            _run_criar_flow(self.bot, interaction, self.owner_id, self.module_slug)
        )


# ---------------------------------------------------------------------------
# Aviso enviado apos o envio da foto — botao "Preencher Dados"
# ---------------------------------------------------------------------------


class _ModalDadosInfluencer(discord.ui.Modal, title="Preencher Dados"):
    instagram = discord.ui.TextInput(
        label="Link do Instagram",
        style=discord.TextStyle.short,
        placeholder="https://www.instagram.com/seuperfil",
        required=False,
        max_length=200,
    )
    tiktok = discord.ui.TextInput(
        label="Link do TikTok",
        style=discord.TextStyle.short,
        placeholder="https://www.tiktok.com/@seuperfil",
        required=False,
        max_length=200,
    )

    def __init__(self, view_ref: "_AvisoFotoView") -> None:
        super().__init__()
        self._view_ref = view_ref

    async def on_submit(self, interaction: discord.Interaction) -> None:
        instagram_url, erro_instagram = _validate_social_url(self.instagram.value, "instagram")
        tiktok_url, erro_tiktok = _validate_social_url(self.tiktok.value, "tiktok")

        erros = [e for e in (erro_instagram, erro_tiktok) if e]
        if erros:
            embed_erro = _embed_msg(
                "\n\n".join(erros) + "\n\nTenta novamente clicando em **Preencher Dados**, "
                "ou clica em **Pular** se preferires não colocar os links.",
                title="Link inválido",
            )
            await interaction.response.send_message(embed=embed_erro, ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        await self._view_ref.finalizar(instagram_url=instagram_url, tiktok_url=tiktok_url)

        await interaction.followup.send(
            embed=_embed_msg("Dados recebidos! A tua foto foi enviada para revisão do staff."),
            ephemeral=True,
        )


class _AvisoFotoView(discord.ui.View):
    """
    View enviada como aviso ao autor da foto, logo apos o bot apagar a
    mensagem original no canal do influencer. O destino desse aviso (canal
    configurado ou DM) e decidido por quem chama esta view — aqui ela so
    cuida dos botoes "Preencher Dados" / "Pular". O autor pode preencher os
    links de Instagram/TikTok ou simplesmente pular essa etapa — em ambos os
    casos o fluxo segue normalmente para o canal de ficha, onde o staff
    aprova ou reprova.
    """

    def __init__(
        self,
        bot: Any,
        autor: discord.Member | discord.User,
        guild_id: int,
        channel_origin_id: int,
        username: str,
        media_files: list[tuple[bytes, str]],
    ) -> None:
        super().__init__(timeout=600)
        self.bot = bot
        self.autor = autor
        self.guild_id = guild_id
        self.channel_origin_id = channel_origin_id
        self.username = username
        self.media_files = media_files
        self.message: discord.Message | None = None
        self._finalizado = False

    @discord.ui.button(label="Preencher Dados", style=discord.ButtonStyle.primary, emoji="<:link:1524198216357117992>")
    async def btn_preencher(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.autor.id:
            await interaction.response.send_message(
                embed=_embed_msg("Só quem enviou a foto pode preencher estes dados."), ephemeral=True
            )
            return
        await interaction.response.send_modal(_ModalDadosInfluencer(self))

    @discord.ui.button(label="Pular", style=discord.ButtonStyle.secondary, emoji="<:skip:1524196132006400060>")
    async def btn_pular(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.autor.id:
            await interaction.response.send_message(
                embed=_embed_msg("Só quem enviou a foto pode pular esta etapa."), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        await self.finalizar(instagram_url=None, tiktok_url=None)
        await interaction.followup.send(
            embed=_embed_msg("Sem problemas! A tua foto foi enviada para revisão do staff sem os links."),
            ephemeral=True,
        )

    async def finalizar(self, *, instagram_url: str | None, tiktok_url: str | None) -> None:
        """Desativa os botoes e encaminha a foto para o canal de ficha do influencer."""
        if self._finalizado:
            return
        self._finalizado = True

        for item in self.children:
            item.disabled = True
        try:
            if self.message:
                await self.message.edit(view=self)
        except Exception:
            pass

        guild = self.bot.get_guild(self.guild_id)
        if guild is None:
            return

        await _enviar_para_ficha(
            bot=self.bot,
            guild=guild,
            entry_channel_id=self.channel_origin_id,
            autor=self.autor,
            media_files=self.media_files,
            username=self.username,
            instagram_url=instagram_url,
            tiktok_url=tiktok_url,
        )

    async def on_timeout(self) -> None:
        # Se o usuario nunca respondeu, seguimos o fluxo sem os links depois
        # de o botao expirar, para nao travar a foto no limbo.
        await self.finalizar(instagram_url=None, tiktok_url=None)


async def _enviar_para_ficha(
    bot: Any,
    guild: discord.Guild,
    entry_channel_id: int,
    autor: discord.Member | discord.User,
    media_files: list[tuple[bytes, str]],
    username: str,
    instagram_url: str | None,
    tiktok_url: str | None,
) -> None:
    """Envia a(s) foto(s) para o canal de ficha do influencer, com botoes de revisao."""
    cfg = _cfg(bot, guild.id)
    entry = next((e for e in cfg.get("influencers", []) if e.get("channel_id") == entry_channel_id), None)
    if entry is None or not media_files:
        return

    ficha_channel_id = entry.get("ficha_channel_id")
    ficha_ch = guild.get_channel(ficha_channel_id) if ficha_channel_id else None
    if not ficha_ch:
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
        links_info = []
        if instagram_url:
            links_info.append(f"Instagram: {instagram_url}")
        if tiktok_url:
            links_info.append(f"TikTok: {tiktok_url}")
        links_str = ("\n" + "\n".join(links_info)) if links_info else ""

        embed_ficha.description = (
            f"Enviada por {autor.mention} (`{autor}`)\n"
            f"Canal de origem: <#{entry_channel_id}>{links_str}"
        )
        embed_ficha.set_image(url=f"attachment://{filename}")
        embed_ficha.set_thumbnail(url=autor.display_avatar.url)
        embed_ficha.set_footer(text=f"Influencer: @{username} \u2022 Hoje")

        if i == 0:
            view_revisao = _RevisaoView(
                bot,
                autor_id=autor.id,
                autor_name=autor.display_name,
                autor_avatar_url=str(autor.display_avatar.url),
                channel_origin_id=entry_channel_id,
                username=username,
                media_files=media_files,
                instagram_url=instagram_url,
                tiktok_url=tiktok_url,
            )
            await ficha_ch.send(
                content=mencoes or None,
                embed=embed_ficha,
                file=file,
                view=view_revisao,
            )
        else:
            await ficha_ch.send(embed=embed_ficha, file=file)


# ---------------------------------------------------------------------------
# Listener Cog — bloquear mensagens + enviar aviso + reencaminhar para ficha
# ---------------------------------------------------------------------------


class SistemaDeInfluencerListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return

        cfg = _cfg(self.bot, message.guild.id)
        influencers: list[dict] = cfg.get("influencers", [])

        for entry in influencers:
            if message.channel.id != entry.get("channel_id"):
                continue

            bloquear = entry.get("bloquear_msgs", False)
            username = entry.get("username", "?")

            tem_media = any(_is_media(a) for a in message.attachments)

            if not tem_media:
                if bloquear:
                    try:
                        await message.delete()
                    except Exception:
                        pass
                return

            autor = message.author
            media_attachments = [a for a in message.attachments if _is_media(a)]

            # Download dos bytes de cada ficheiro enquanto a mensagem ainda existe
            media_files: list[tuple[bytes, str]] = []
            for a in media_attachments:
                try:
                    data = await a.read()
                    media_files.append((data, a.filename))
                except Exception:
                    pass

            # Apaga a mensagem original no canal do influencer
            try:
                await message.delete()
            except Exception:
                pass

            if not media_files:
                return

            # ------------------------------------------------------------
            # O passo "Preencher Dados" acontece SEMPRE e usa uma mensagem
            # FIXA (DEFAULT_AVISO_MENSAGEM), sem nenhuma relacao com o
            # "Configurar Mensagem" do painel — aquele e usado mais adiante,
            # apenas quando o staff aprova a foto (ver _RevisaoView).
            #
            # Este aviso e enviado por DM ao autor; se a DM estiver
            # fechada, cai como ultimo recurso no proprio canal do
            # influencer, para a foto nao se perder.
            #
            # Quem preenche (ou pula) e sempre o proprio usuario, nunca o
            # staff. So depois disso a foto segue para o canal de ficha,
            # onde o staff aprova ou reprova normalmente.
            # ------------------------------------------------------------
            texto = _formatar_aviso(None, autor, username)
            embed_aviso = discord.Embed(
                description=texto,
                color=0xFFFFFF,
            )
            embed_aviso.set_author(
                name=str(autor),
                icon_url=autor.display_avatar.url,
            )
            view_aviso = _AvisoFotoView(
                self.bot,
                autor=autor,
                guild_id=message.guild.id,
                channel_origin_id=entry.get("channel_id"),
                username=username,
                media_files=media_files,
            )

            aviso_msg: discord.Message | None = None

            # 1) Tenta DM
            try:
                dm = await autor.create_dm()
                aviso_msg = await dm.send(embed=embed_aviso, view=view_aviso)
            except (discord.Forbidden, discord.HTTPException):
                aviso_msg = None

            # 2) DM fechada -> usa o proprio canal do influencer como
            #    ultimo recurso, para a foto nao se perder
            if aviso_msg is None:
                fallback_ch = message.channel
                if fallback_ch:
                    try:
                        embed_aviso.description = (
                            f"{autor.mention}\n\n{embed_aviso.description}\n\n"
                            "*(Não consegui te mandar DM, por isso o aviso foi enviado aqui.)*"
                        )
                        aviso_msg = await fallback_ch.send(embed=embed_aviso, view=view_aviso)
                    except Exception:
                        aviso_msg = None

            if aviso_msg:
                view_aviso.message = aviso_msg
            else:
                # Nada funcionou — segue sem os links, para nao perder a foto.
                await _enviar_para_ficha(
                    bot=self.bot,
                    guild=message.guild,
                    entry_channel_id=entry.get("channel_id"),
                    autor=autor,
                    media_files=media_files,
                    username=username,
                    instagram_url=None,
                    tiktok_url=None,
                )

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
        media_files: list[tuple[bytes, str]],
        instagram_url: str | None = None,
        tiktok_url: str | None = None,
    ) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.autor_id = autor_id
        self.autor_name = autor_name
        self.autor_avatar_url = autor_avatar_url
        self.channel_origin_id = channel_origin_id
        self.username = username
        self.media_files = media_files
        self.instagram_url = instagram_url
        self.tiktok_url = tiktok_url

    async def _has_permission(self, interaction: discord.Interaction, entry: dict) -> bool:
        cargo_ids: list[int] = entry.get("cargo_ids", [])
        if not cargo_ids:
            return interaction.user.guild_permissions.manage_messages
        member_role_ids = {r.id for r in interaction.user.roles}
        return bool(member_role_ids & set(cargo_ids))

    def _find_entry(self, guild: discord.Guild) -> dict | None:
        cfg = _cfg(self.bot, guild.id)
        for entry in cfg.get("influencers", []):
            if entry.get("channel_id") == self.channel_origin_id:
                return entry
        return None

    @discord.ui.button(label="Aprovar", style=discord.ButtonStyle.success, row=0)
    async def btn_aprovar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        entry = self._find_entry(interaction.guild)
        if not entry or not await self._has_permission(interaction, entry):
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return

        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)

        # ------------------------------------------------------------
        # Resolve o canal de destino com fallback para fetch_channel,
        # porque get_channel depende do cache do gateway e pode
        # devolver None silenciosamente (ex.: apos restart do bot).
        # ------------------------------------------------------------
        origin_ch = interaction.guild.get_channel(self.channel_origin_id)
        if origin_ch is None:
            try:
                origin_ch = await interaction.guild.fetch_channel(self.channel_origin_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                origin_ch = None

        discord_url = await _resolver_discord_url(self.bot, interaction.guild, entry)

        # ----------------------------------------------------------------
        # Publicar cada ficheiro no canal do influencer usando PostAprovadoInfluencer
        # com os links de Discord/Instagram/TikTok ja predefinidos
        # ----------------------------------------------------------------
        enviados = 0
        erro_envio: str | None = None

        if origin_ch is None:
            erro_envio = (
                f"Não encontrei o canal do influencer (<#{self.channel_origin_id}>). "
                "Confirma se o bot ainda tem acesso a ele e se o ID guardado esta correto."
            )
        elif not self.media_files:
            erro_envio = "Não havia nenhuma foto/vídeo guardado para publicar."
        else:
            for data, filename in self.media_files:
                try:
                    discord_file = discord.File(io.BytesIO(data), filename=filename)

                    post_view = PostAprovadoInfluencer(
                        filename=filename,
                        author_id=self.autor_id,
                        author_name=self.autor_name,
                        author_avatar_url=self.autor_avatar_url,
                        guild_id=interaction.guild.id,
                        username=self.username,
                        curtidas=0,
                        instagram_url=self.instagram_url,
                        tiktok_url=self.tiktok_url,
                        discord_url=discord_url,
                        bot=self.bot,
                    )

                    await origin_ch.send(file=discord_file, view=post_view)
                    enviados += 1
                except discord.Forbidden:
                    erro_envio = (
                        f"Não tenho permissão para enviar mensagens/anexos em {origin_ch.mention}. "
                        "Verifica as permissoes do bot nesse canal (Enviar Mensagens, Anexar Arquivos, Usar Componentes)."
                    )
                    break
                except discord.HTTPException as exc:
                    erro_envio = f"O Discord recusou o envio da foto ({exc})."
                    break

        cfg = _cfg(self.bot, interaction.guild.id)
        autor_mention = f"<@{self.autor_id}>"

        # ------------------------------------------------------------
        # "Configurar Mensagem" — se um canal foi definido no painel, o
        # bot publica ali o aviso de aprovacao, com {autor} substituido
        # pelo autor DESTA foto (varia a cada aprovacao) e {username}
        # pelo influencer. Se nenhum canal foi configurado, nada e enviado
        # aqui (essa etapa e opcional).
        # ------------------------------------------------------------
        aviso_channel_id = entry.get("aviso_channel_id")
        if aviso_channel_id:
            aviso_ch = interaction.guild.get_channel(aviso_channel_id)
            if aviso_ch is None:
                try:
                    aviso_ch = await interaction.guild.fetch_channel(aviso_channel_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    aviso_ch = None
            if aviso_ch:
                texto_aprovacao = (entry.get("aviso_mensagem") or DEFAULT_APROVACAO_MENSAGEM)
                texto_aprovacao = texto_aprovacao.replace("{autor}", autor_mention)
                texto_aprovacao = texto_aprovacao.replace("{username}", f"@{self.username}")
                try:
                    await aviso_ch.send(embed=_embed_msg(texto_aprovacao))
                except (discord.Forbidden, discord.HTTPException):
                    pass

        # Log global
        log_ch_id = cfg.get("log_channel_id")
        if log_ch_id:
            log_ch = interaction.guild.get_channel(log_ch_id)
            if log_ch:
                embed_log = discord.Embed(
                    title="Foto Aprovada",
                    description=(
                        f"Influencer: @{self.username}\n"
                        f"Autor: {autor_mention}\n"
                        f"Aprovado por: {interaction.user.mention}"
                        + (f"\n Falha ao publicar: {erro_envio}" if erro_envio else "")
                    ),
                    color=0xFFFFFF,
                )
                await log_ch.send(embed=embed_log)

        if erro_envio:
            await interaction.followup.send(
                embed=_embed_msg(
                    f"Aprovação registada, mas houve um problema ao publicar no canal do influencer:\n{erro_envio}"
                ),
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                embed=_embed_msg(f"Foto aprovada e enviada para o canal ({enviados} publicação(ões))."),
                ephemeral=True,
            )

    @discord.ui.button(label="Reprovar", style=discord.ButtonStyle.danger, row=0)
    async def btn_reprovar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        entry = self._find_entry(interaction.guild)
        if not entry or not await self._has_permission(interaction, entry):
            await interaction.response.send_message(embed=_embed_msg("Sem permissão."), ephemeral=True)
            return

        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)

        autor = interaction.guild.get_member(self.autor_id)
        autor_mention = autor.mention if autor else f"<@{self.autor_id}>"

        if autor:
            try:
                await autor.send(
                    embed=_embed_msg(f"A tua foto para **@{self.username}** foi reprovada pelo staff.")
                )
            except Exception:
                pass

        cfg = _cfg(self.bot, interaction.guild.id)
        log_ch_id = cfg.get("log_channel_id")
        if log_ch_id:
            log_ch = interaction.guild.get_channel(log_ch_id)
            if log_ch:
                embed_log = discord.Embed(
                    title="Foto Reprovada",
                    description=(
                        f"Influencer: @{self.username}\n"
                        f"Autor: {autor_mention}\n"
                        f"Reprovado por: {interaction.user.mention}"
                    ),
                    color=0xFFFFFF,
                )
                await log_ch.send(embed=embed_log)

        await interaction.followup.send(embed=_embed_msg("Foto reprovada. O autor foi notificado."), ephemeral=True)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------


async def setup(bot: Any) -> None:
    await bot.add_cog(SistemaDeInfluencerListener(bot))