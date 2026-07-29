"""
config_solicitar_familia.py - Sistema de Solicitação de Família (OrionBot)

Painel público (Components V2) com um menu de seleção que permite:
  - "Solicitar Família"        -> abre um canal de ticket para o processo de criação.
  - "Entrar Família"           -> abre um segundo menu perguntando o motivo da entrada
                                   e envia uma ficha de solicitação para o canal de fichas.

Assunções feitas (ajustar se necessário):
  - As famílias já existentes são lidas da seção "config_familias" (módulo VIP Família),
    usando os campos "families", "owner_id" e "role_id".
  - Podem aprovar/recusar uma solicitação: administradores, o dono da família e
    qualquer membro com um dos "Cargos Permitidos" configurados neste módulo.
  - "Configurar Embed" agora usa o mesmo construtor de blocos em Components V2 do
    builder de DM (Texto/Seção, Galeria, Separador + Cor), com preview ao vivo num
    followup ephemeral, em vez do antigo modal de título/descrição/banner.
"""
from __future__ import annotations

import asyncio
import copy
import re
from datetime import datetime, timezone
from typing import Any

import aiohttp
import discord
from discord.ext import commands
from discord.http import Route

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Solicitar Entrada Família",
    "description": "Painel público de solicitação de entrada/criação de famílias, com fichas de aprovação e tickets.",
}

SECTION = "config_solicitar_familia"
TITLE = "Solicitar Entrada Família"
DESCRIPTION = "Painel público de solicitação de entrada/criação de famílias, com fichas de aprovação e tickets."

# Seção onde o módulo VIP Família (config_geral.py) guarda as famílias existentes.
FAMILIAS_SECTION = "config_familias"

CUSTOM_ID_PREFIX = "sef"

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "painel_channel_id": None,
    "solicitacao_channel_id": None,
    "ticket_category_id": None,
    "cargos_permitidos": [],
    "painel_message_id": None,
    "embed_color": 0x9B59B6,
    "embed_blocks": [],
}

_COR_PAINEL = 0x2B2D31

# Labels amigáveis para os tipos de bloco no menu "Editar item"
_BLOCK_TYPE_LABELS: dict[str, str] = {
    "section": "Texto / Seção",
    "gallery": "Galeria",
    "separator": "Separador",
}

_EMPTY_PREVIEW_DESC = (
    "*Nenhum conteúdo adicionado ainda. Use o menu \"Adicionar item\" abaixo "
    "para montar o embed do painel.*"
)


# ---------------------------------------------------------------------------
# Helpers de config
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = copy.deepcopy(value)
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _familias_cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    """Leitura da seção do módulo VIP Família — apenas leitura aqui."""
    return bot.get_config_section(guild_id, FAMILIAS_SECTION)


def _channel_display(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "`Não definido`"
    channel = guild.get_channel(channel_id)
    return channel.mention if channel else "`Canal removido`"


def _cargos_display(guild: discord.Guild, ids: list[int]) -> str:
    if not ids:
        return "`Nenhum definido`"
    mentions = [r.mention for rid in ids if (r := guild.get_role(rid))]
    return ", ".join(mentions) if mentions else "`Nenhum definido`"


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


def _pode_aprovar(member: discord.Member, cfg: dict[str, Any], fam: dict[str, Any] | None) -> bool:
    if member.guild_permissions.administrator:
        return True
    if fam and fam.get("owner_id") == member.id:
        return True
    permitidos = set(cfg.get("cargos_permitidos", []))
    if permitidos and any(r.id in permitidos for r in member.roles):
        return True
    return False


_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
_PROBE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
}


async def _probe_image_url(url: str) -> tuple[bool, str | None]:
    """Confere se a URL aponta pra uma imagem acessível publicamente antes de salvar."""
    timeout = aiohttp.ClientTimeout(total=8)
    try:
        async with aiohttp.ClientSession(timeout=timeout, headers=_PROBE_HEADERS) as session:
            async def _check(method: str) -> tuple[bool, str | None]:
                async with session.request(method, url, allow_redirects=True) as resp:
                    if resp.status >= 400:
                        return False, f"HTTP {resp.status}"
                    content_type = resp.headers.get("Content-Type", "")
                    if content_type.startswith("image/"):
                        return True, None
                    if url.lower().split("?")[0].endswith(_IMAGE_EXTENSIONS):
                        return True, None
                    return False, f"Content-Type inesperado: `{content_type or 'desconhecido'}`"

            try:
                ok, reason = await _check("HEAD")
            except aiohttp.ClientError:
                ok, reason = False, "Falha de conexão"
            if not ok:
                try:
                    ok, reason = await _check("GET")
                except aiohttp.ClientError:
                    ok, reason = False, reason or "Falha de conexão"
            return ok, reason
    except asyncio.TimeoutError:
        return False, "Tempo esgotado ao tentar acessar a imagem"
    except Exception as exc:  # noqa: BLE001
        return False, f"Erro inesperado: {exc}"


# ---------------------------------------------------------------------------
# Helpers HTTP de followup (necessários para enviar/editar Components V2 em
# mensagens ephemeral do builder de embed — a lib não builda `view=` junto
# com `flags=IS_COMPONENTS_V2`, então falamos direto com o webhook da interação,
# no mesmo padrão de `bot.http.request(Route(...))` já usado no resto do módulo).
# ---------------------------------------------------------------------------

async def _http_post_followup(interaction: discord.Interaction, payload: dict[str, Any]) -> dict[str, Any] | None:
    route = Route(
        "POST",
        "/webhooks/{application_id}/{interaction_token}",
        application_id=interaction.client.application_id,
        interaction_token=interaction.token,
    )
    try:
        return await interaction.client.http.request(route, json=payload, params={"wait": "true"})
    except discord.HTTPException:
        return None


async def _http_patch_followup(
    interaction: discord.Interaction, message_id: int, payload: dict[str, Any]
) -> dict[str, Any] | None:
    route = Route(
        "PATCH",
        "/webhooks/{application_id}/{interaction_token}/messages/{message_id}",
        application_id=interaction.client.application_id,
        interaction_token=interaction.token,
        message_id=message_id,
    )
    try:
        return await interaction.client.http.request(route, json=payload)
    except discord.HTTPException:
        return None


# ---------------------------------------------------------------------------
# Painel público (Components V2) — construção a partir de blocos e publicação
# ---------------------------------------------------------------------------

def _build_block_components(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Converte a lista de blocos guardada em cfg["embed_blocks"] nos
    componentes internos (V2) do container do painel — mesma lógica de
    blocos do builder de DM (section / gallery / separator)."""
    out: list[dict[str, Any]] = []

    for block in blocks:
        btype = block.get("type")

        if btype == "section":
            text = block.get("text") or ""
            button_label = (block.get("button_label") or "").strip()
            button_url = (block.get("button_url") or "").strip()
            image_url = (block.get("image_url") or "").strip()

            if button_label and button_url:
                out.append({
                    "type": 9,  # Section
                    "components": [{"type": 10, "content": text}],
                    "accessory": {
                        "type": 2,       # Button
                        "style": 5,      # Link
                        "label": button_label[:80],
                        "url": button_url,
                    },
                })
                if image_url:
                    out.append({"type": 12, "items": [{"media": {"url": image_url}}]})  # Media Gallery
            elif image_url:
                out.append({
                    "type": 9,  # Section
                    "components": [{"type": 10, "content": text}],
                    "accessory": {"type": 11, "media": {"url": image_url}},  # Thumbnail
                })
            else:
                out.append({"type": 10, "content": text})  # Text Display

        elif btype == "gallery":
            images = block.get("images", [])
            if images:
                out.append({"type": 12, "items": [{"media": {"url": u}} for u in images[:10]]})

        elif btype == "separator":
            out.append({
                "type": 14,  # Separator
                "divider": bool(block.get("has_line", False)),
                "spacing": block.get("spacing", 1),
            })

    return out


def _painel_select_action_row() -> dict[str, Any]:
    """Action row fixa do painel público. Os `value` internos ("criar"/"entrar")
    são mantidos por compatibilidade com o resto da lógica (listener, custom_ids);
    apenas os labels visíveis foram ajustados."""
    return {
        "type": 1,  # Action Row
        "components": [
            {
                "type": 3,  # String Select
                "custom_id": f"{CUSTOM_ID_PREFIX}:menu:select",
                "placeholder": "Selecione uma opção...",
                "options": [
                    {
                        "label": "Solicitar criação de família",
                        "value": "criar",
                        "description": "Abre um ticket para criar a sua própria família",                 
                    },
                    {
                        "label": "Solicitar entrada na família",
                        "value": "entrar",
                        "description": "Escolhe uma família e envia o motivo da entrada",
                    },
                ],
            }
        ],
    }


def _build_painel_components(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    color = cfg.get("embed_color", DEFAULTS["embed_color"])
    blocks = cfg.get("embed_blocks", [])

    inner = _build_block_components(blocks)
    if not inner:
        inner = [{"type": 10, "content": _EMPTY_PREVIEW_DESC}]

    container_components: list[dict[str, Any]] = list(inner)
    container_components.append({"type": 14, "divider": True, "spacing": 1})  # Separator
    container_components.append(_painel_select_action_row())

    return [{"type": 17, "accent_color": color, "components": container_components}]


async def _publicar_painel(bot: Any, guild: discord.Guild, cfg: dict[str, Any]) -> None:
    """Apaga a mensagem antiga do painel (se existir) e publica uma nova."""
    channel_id = cfg.get("painel_channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if not channel:
        return

    old_id = cfg.get("painel_message_id")
    if old_id:
        route = Route(
            "DELETE",
            "/channels/{channel_id}/messages/{message_id}",
            channel_id=channel.id,
            message_id=old_id,
        )
        try:
            await bot.http.request(route)
        except discord.HTTPException:
            pass

    payload = {"flags": 1 << 15, "components": _build_painel_components(cfg)}  # IS_COMPONENTS_V2
    route = Route("POST", "/channels/{channel_id}/messages", channel_id=channel.id)
    try:
        data = await bot.http.request(route, json=payload)
        cfg["painel_message_id"] = int(data["id"])
        _save(bot)
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------------------
# Painel de administração (comando /solicitarfamiliapainel)
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg = _cfg(bot, guild.id)

    status_ico = "🟢" if cfg.get("enabled") else "🔴"
    status_txt = "(Ativado)" if cfg.get("enabled") else "(Desativado)"

    embed = discord.Embed(title=TITLE, color=_COR_PAINEL)
    embed.add_field(
        name="ℹ️ Informações",
        value=(
            f"Status: {status_ico} `{status_txt}`\n"
            f"Canal Painel: {_channel_display(guild, cfg.get('painel_channel_id'))}\n"
            f"Canal Solicitação: {_channel_display(guild, cfg.get('solicitacao_channel_id'))}\n"
            f"Cargos Permitidos: {_cargos_display(guild, cfg.get('cargos_permitidos', []))}"
        ),
        inline=False,
    )
    embed.add_field(
        name="👤 Observações",
        value=(
            "**Canal Painel:** canal onde o painel de solicitação de entrada será enviado "
            "para os membros clicarem.\n"
            "**Canal Solicitação:** canal onde as fichas dos candidatos serão enviadas "
            "para aprovação dos responsáveis.\n"
            "**Cargos Permitidos:** cargos que também podem aprovar e recusar solicitações, "
            "além do dono e dos representantes da família."
        ),
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.timestamp = datetime.now(timezone.utc)
    if bot.user and bot.user.display_avatar:
        embed.set_footer(text=f"Página: {TITLE}", icon_url=bot.user.display_avatar.url)
    else:
        embed.set_footer(text=f"Página: {TITLE}")

    view = ConfigView(bot, owner_id or 0, "solicitar_familia", guild_id=guild.id)
    return embed, view


async def _refresh_main_panel(bot: Any, guild: discord.Guild, message: discord.Message | None, owner_id: int) -> None:
    if message is None:
        return
    embed, view = await build_panel(guild, bot, None, owner_id=owner_id)
    try:
        await message.edit(embed=embed, view=view)
    except discord.HTTPException:
        pass


class ConfigView(discord.ui.View):
    def __init__(
        self,
        bot: Any,
        owner_id: int,
        module_slug: str,
        *,
        guild_id: int | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

        cfg = _cfg(bot, guild_id) if guild_id else copy.deepcopy(DEFAULTS)

        self.add_item(_BackButton(module_slug))
        self.add_item(_ToggleButton(cfg.get("enabled", False)))
        self.add_item(_ConfigurarCanaisButton())
        self.add_item(_ConfigurarCargosButton())
        self.add_item(_ConfigurarEmbedButton())
        self.add_item(_ResetButton())


class _BackButton(discord.ui.Button):
    def __init__(self, module_slug: str) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)
        self.module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        from bot.exts.backend.menu import go_back_to_module
        await go_back_to_module(interaction, self.module_slug)


class _ToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(view.bot)

        if cfg["enabled"]:
            await _publicar_painel(view.bot, interaction.guild, cfg)

        await _refresh_main_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Configurar Canais
# ---------------------------------------------------------------------------

class _ConfigurarCanaisButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Canais", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        embed = discord.Embed(
            title="Configurar Canais",
            description="Escolha qual canal deseja definir.",
            color=0x3498DB,
        )
        sub_view = _CanaisSubView(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_message(embed=embed, view=sub_view, ephemeral=True)


class _CanaisSubView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message
        self.add_item(_SetChannelSubButton("painel_channel_id", "Canal Painel"))
        self.add_item(_SetChannelSubButton("solicitacao_channel_id", "Canal Solicitação"))
        self.add_item(_SetCategorySubButton())


class _SetChannelSubButton(discord.ui.Button):
    def __init__(self, key: str, label: str) -> None:
        super().__init__(label=label, style=discord.ButtonStyle.secondary)
        self.key = key

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _CanaisSubView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"Mencione o canal de texto para **{self.label}**, ou escreva `resetar` para limpar. "
            "Você tem 30 segundos.",
            ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await view.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "resetar":
            cfg[self.key] = None
            _save(view.bot)
            await interaction.followup.send("Canal removido.", ephemeral=True)
        else:
            match = re.search(r"\d{15,20}", val)
            channel = interaction.guild.get_channel(int(match.group())) if match else None
            if channel and isinstance(channel, discord.TextChannel):
                cfg[self.key] = channel.id
                _save(view.bot)
                await interaction.followup.send(f"Canal definido: {channel.mention}", ephemeral=True)
            else:
                await interaction.followup.send("Mencione um canal de texto válido.", ephemeral=True)
                return

        if cfg.get("enabled") and self.key == "painel_channel_id":
            await _publicar_painel(view.bot, interaction.guild, cfg)

        await _refresh_main_panel(view.bot, interaction.guild, view.panel_message, view.owner_id)


class _SetCategorySubButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Categoria de Tickets", style=discord.ButtonStyle.secondary)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _CanaisSubView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Envie o **ID da categoria** onde os tickets de criação de família serão abertos, "
            "ou escreva `resetar` para limpar. Você tem 30 segundos.",
            ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await view.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "resetar":
            cfg["ticket_category_id"] = None
            _save(view.bot)
            await interaction.followup.send("Categoria removida.", ephemeral=True)
        else:
            match = re.search(r"\d{15,20}", val)
            category = interaction.guild.get_channel(int(match.group())) if match else None
            if category and isinstance(category, discord.CategoryChannel):
                cfg["ticket_category_id"] = category.id
                _save(view.bot)
                await interaction.followup.send(f"Categoria definida: `{category.name}`", ephemeral=True)
            else:
                await interaction.followup.send("Envie o ID de uma categoria válida.", ephemeral=True)
                return

        await _refresh_main_panel(view.bot, interaction.guild, view.panel_message, view.owner_id)


# ---------------------------------------------------------------------------
# Configurar Cargos
# ---------------------------------------------------------------------------

class _ConfigurarCargosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Cargos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Mencione todos os cargos permitidos (pode marcar vários na mesma mensagem), "
            "ou escreva `resetar` para limpar. Você tem 30 segundos.",
            ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await view.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if msg.content.strip().lower() == "resetar":
            cfg["cargos_permitidos"] = []
            _save(view.bot)
            await interaction.followup.send("Cargos permitidos removidos.", ephemeral=True)
        elif msg.role_mentions:
            cfg["cargos_permitidos"] = [r.id for r in msg.role_mentions]
            _save(view.bot)
            mentions = ", ".join(r.mention for r in msg.role_mentions)
            await interaction.followup.send(f"Cargos definidos: {mentions}", ephemeral=True)
        else:
            await interaction.followup.send("Mencione ao menos um cargo válido.", ephemeral=True)
            return

        await _refresh_main_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Configurar Embed — builder de blocos Components V2 (igual ao builder de DM)
# ---------------------------------------------------------------------------

class _ConfigurarEmbedButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Embed", style=discord.ButtonStyle.primary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        builder = _EmbedBuilderView(view.bot, view.owner_id, interaction.guild_id, interaction.message)
        await _open_embed_builder(interaction, builder)


def _embed_builder_payload(builder: "_EmbedBuilderView") -> dict[str, Any]:
    inner = _build_block_components(builder.draft_blocks)
    if inner:
        container: dict[str, Any] = {"type": 17, "components": inner}
    else:
        container = {
            "type": 17,
            "components": [
                {"type": 10, "content": "## Preview do Embed do Painel (V2)"},
                {"type": 14, "divider": False, "spacing": 1},
                {"type": 10, "content": _EMPTY_PREVIEW_DESC},
            ],
        }
    container["accent_color"] = builder.draft_color

    outer: list[Any] = [container, {"type": 14, "divider": True, "spacing": 1}]
    outer.extend(builder.to_components())

    return {
        "components": outer,
        "flags": 1 << 15,
        "embeds": [],
        "attachments": [],
        "content": "",
    }


async def _open_embed_builder(interaction: discord.Interaction, builder: "_EmbedBuilderView") -> None:
    payload = _embed_builder_payload(builder)
    data = await _http_post_followup(interaction, payload)
    if data and data.get("id"):
        try:
            msg_id = int(data["id"])
            builder.message_id = msg_id
            interaction.client._connection.store_view(builder, msg_id)
        except (KeyError, ValueError):
            pass
    else:
        await interaction.followup.send(
            "Não foi possível abrir o editor de embed. Verifique a ligação e tente novamente.",
            ephemeral=True,
        )


async def _patch_embed_builder(interaction: discord.Interaction, builder: "_EmbedBuilderView") -> None:
    builder.rebuild()
    payload = _embed_builder_payload(builder)

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    if builder.message_id:
        await _http_patch_followup(interaction, builder.message_id, payload)
        try:
            interaction.client._connection.store_view(builder, builder.message_id)
        except Exception:
            pass


class _EmbedBuilderView(discord.ui.View):
    """Builder ephemeral do embed do painel público, em Components V2.
    Layout igual ao builder de DM:
      Row 0: Select "Adicionar item"
      Row 1: Select "Editar item"
      Row 2: Botão Cor | Botão Salvar
    """

    def __init__(self, bot: Any, owner_id: int, guild_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(timeout=600)
        self.bot = bot
        self.owner_id = owner_id
        self.guild_id = guild_id
        self.panel_message = panel_message
        self.message_id: int | None = None

        cfg = _cfg(bot, guild_id)
        self.draft_blocks: list[dict[str, Any]] = copy.deepcopy(cfg.get("embed_blocks", []))
        self.draft_color: int = cfg.get("embed_color", DEFAULTS["embed_color"])

        self._add_items()

    def _add_items(self) -> None:
        self.add_item(_EmbedAddItemSelect(self))
        self.add_item(_EmbedEditItemSelect(self))
        self.add_item(_EmbedColorButton(self))
        self.add_item(_EmbedSaveButton(self))
        self.add_item(_EmbedSendButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()

    def _check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id


class _EmbedAddItemSelect(discord.ui.Select):
    def __init__(self, builder: _EmbedBuilderView) -> None:
        options = [
            discord.SelectOption(
                label="Texto / Seção",
                value="section",
                description="Texto com imagem e/ou botão de link opcionais",
            ),
            discord.SelectOption(
                label="Galeria",
                value="gallery",
                description="Uma ou mais imagens grandes",
            ),
            discord.SelectOption(
                label="Separador",
                value="separator",
                description="Linha ou espaço entre blocos",
            ),
            discord.SelectOption(
                label="Resetar Tudo",
                value="reset",
                description="Remove todos os blocos configurados",
            ),
        ]
        super().__init__(placeholder="Adicionar item", options=options, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        btype = self.values[0]

        if btype == "reset":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            self.builder.draft_blocks = []
            await _patch_embed_builder(interaction, self.builder)

        elif btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(_EmbedSectionModal(self.builder)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass

        elif btype == "separator":
            await _open_embed_separator_view(interaction, self.builder)

        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(_EmbedGalleryModal(self.builder)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class _EmbedEditItemSelect(discord.ui.Select):
    def __init__(self, builder: _EmbedBuilderView) -> None:
        blocks = builder.draft_blocks
        options = []

        for i, block in enumerate(blocks):
            btype = block.get("type", "")
            label = _BLOCK_TYPE_LABELS.get(btype, btype)

            if btype == "section":
                has_img = "img " if (block.get("image_url") or "").strip() else ""
                txt = (block.get("text", "") or "-")[:35]
                preview = f"{has_img}{txt}".strip()
            elif btype == "gallery":
                n = len(block.get("images", []))
                preview = f"{n} imagem(ns)"
            elif btype == "separator":
                preview = "com linha" if block.get("has_line") else "sem linha"
            else:
                preview = ""

            options.append(discord.SelectOption(
                label=f"[{i + 1}] {label}",
                value=str(i),
                description=(preview[:50] if preview else "Clica para editar"),
            ))

        disabled = not options
        if disabled:
            options = [discord.SelectOption(label="Nenhum item adicionado", value="_none")]

        super().__init__(placeholder="Editar item", options=options, disabled=disabled, row=1)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        if self.values[0] == "_none":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            return

        idx = int(self.values[0])
        block = self.builder.draft_blocks[idx]
        btype = block.get("type")

        if btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(_EmbedSectionModal(self.builder, edit_index=idx)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        elif btype == "separator":
            await _open_embed_separator_view(interaction, self.builder, edit_index=idx)
        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(_EmbedGalleryModal(self.builder, edit_index=idx)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        else:
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class _EmbedColorButton(discord.ui.Button):
    def __init__(self, builder: _EmbedBuilderView) -> None:
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(
                    interaction.response.send_modal(_EmbedColorModal(self.builder)),
                    timeout=2.5,
                )
            except (asyncio.TimeoutError, discord.HTTPException):
                pass


class _EmbedSaveButton(discord.ui.Button):
    def __init__(self, builder: _EmbedBuilderView) -> None:
        super().__init__(label="Salvar", style=discord.ButtonStyle.success, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        bot = self.builder.bot
        cfg = _cfg(bot, self.builder.guild_id)
        cfg["embed_blocks"] = copy.deepcopy(self.builder.draft_blocks)
        cfg["embed_color"] = self.builder.draft_color
        _save(bot)

        guild = interaction.guild
        if cfg.get("enabled") and guild:
            await _publicar_painel(bot, guild, cfg)

        confirm_payload = {
            "components": [{"type": 10, "content": "**Embed do painel guardado com sucesso!**\nPodes fechar esta janela."}],
            "flags": 1 << 15,
            "embeds": [],
            "attachments": [],
            "content": "",
        }
        if self.builder.message_id:
            await _http_patch_followup(interaction, self.builder.message_id, confirm_payload)
        else:
            try:
                await interaction.followup.send("Guardado com sucesso!", ephemeral=True)
            except Exception:
                pass

        if guild:
            await _refresh_main_panel(bot, guild, self.builder.panel_message, self.builder.owner_id)


class _EmbedSendButton(discord.ui.Button):
    def __init__(self, builder: _EmbedBuilderView) -> None:
        super().__init__(label="Enviar", style=discord.ButtonStyle.primary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        bot = self.builder.bot
        guild = interaction.guild
        cfg = _cfg(bot, self.builder.guild_id)

        channel_id = cfg.get("painel_channel_id")
        channel = guild.get_channel(channel_id) if (guild and channel_id) else None

        if not channel:
            error_payload = {
                "components": [{
                    "type": 10,
                    "content": (
                        "**Nenhum Canal Painel configurado (ou canal removido).**\n"
                        "Define o Canal Painel em \"Configurar Canais\" antes de enviar."
                    ),
                }],
                "flags": 1 << 15,
                "embeds": [],
                "attachments": [],
                "content": "",
            }
            if self.builder.message_id:
                await _http_patch_followup(interaction, self.builder.message_id, error_payload)
            else:
                try:
                    await interaction.followup.send(
                        "Nenhum Canal Painel configurado. Define-o em \"Configurar Canais\" primeiro.",
                        ephemeral=True,
                    )
                except Exception:
                    pass
            return

        # Salva o rascunho atual e marca o sistema como ativo antes de publicar
        cfg["embed_blocks"] = copy.deepcopy(self.builder.draft_blocks)
        cfg["embed_color"] = self.builder.draft_color
        cfg["enabled"] = True
        _save(bot)

        await _publicar_painel(bot, guild, cfg)

        confirm_payload = {
            "components": [{
                "type": 10,
                "content": f"**Embed enviado com sucesso em {channel.mention}!**\nPodes fechar esta janela.",
            }],
            "flags": 1 << 15,
            "embeds": [],
            "attachments": [],
            "content": "",
        }
        if self.builder.message_id:
            await _http_patch_followup(interaction, self.builder.message_id, confirm_payload)
        else:
            try:
                await interaction.followup.send(f"Embed enviado em {channel.mention}!", ephemeral=True)
            except Exception:
                pass

        await _refresh_main_panel(bot, guild, self.builder.panel_message, self.builder.owner_id)


# -- Modais do builder de embed (section, gallery, color) -------------------

class _EmbedSectionModal(discord.ui.Modal, title="Adicionar Texto / Seção"):
    image_url = discord.ui.TextInput(
        label="URL da imagem (opcional)",
        style=discord.TextStyle.short,
        required=False,
        max_length=512,
        placeholder="https://exemplo.com/banner.png",
    )
    text = discord.ui.TextInput(
        label="Texto (suporta markdown do Discord)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
        placeholder="Ex: Utilize o menu abaixo para solicitar entrada ou criar sua família!",
    )
    button_label = discord.ui.TextInput(
        label="Texto do botão (opcional)",
        style=discord.TextStyle.short,
        required=False,
        max_length=80,
        placeholder="Ex: Ver Regras",
    )
    button_url = discord.ui.TextInput(
        label="URL do botão (opcional)",
        style=discord.TextStyle.short,
        required=False,
        max_length=512,
        placeholder="https://exemplo.com",
    )

    def __init__(self, builder: _EmbedBuilderView, *, edit_index: int | None = None) -> None:
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.draft_blocks[edit_index]
            self.image_url.default = b.get("image_url", "")
            self.text.default = b.get("text", "")
            self.button_label.default = b.get("button_label", "")
            self.button_url.default = b.get("button_url", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        image_url = self.image_url.value.strip()
        if image_url:
            ok, reason = await _probe_image_url(image_url)
            if not ok:
                try:
                    await interaction.response.send_message(
                        f"Não consegui validar essa imagem: `{reason}`.", ephemeral=True,
                    )
                except Exception:
                    pass
                return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        block = {
            "type": "section",
            "image_url": image_url,
            "text": self.text.value,
            "button_label": self.button_label.value.strip(),
            "button_url": self.button_url.value.strip(),
        }
        if self.edit_index is not None:
            self.builder.draft_blocks[self.edit_index] = block
        else:
            self.builder.draft_blocks.append(block)
        await _patch_embed_builder(interaction, self.builder)


class _EmbedGalleryModal(discord.ui.Modal, title="Galeria de Imagens"):
    links = discord.ui.TextInput(
        label="Links de imagens (um por linha)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=4000,
        placeholder="https://exemplo.com/imagem1.png\nhttps://exemplo.com/imagem2.png",
    )

    def __init__(self, builder: _EmbedBuilderView, *, edit_index: int | None = None) -> None:
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.draft_blocks[edit_index]
            imgs = block.get("images", [])
            if imgs:
                self.links.default = "\n".join(imgs[:10])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        raw_links = self.links.value or ""
        urls = [u.strip() for u in raw_links.strip().splitlines() if u.strip()][:10]
        if not urls:
            try:
                await interaction.followup.send(
                    "Nenhum link válido fornecido. Adiciona pelo menos um URL de imagem.",
                    ephemeral=True,
                )
            except Exception:
                pass
            return
        block = {"type": "gallery", "images": urls}
        if self.edit_index is not None and 0 <= self.edit_index < len(self.builder.draft_blocks):
            self.builder.draft_blocks[self.edit_index] = block
        else:
            self.builder.draft_blocks.append(block)
        await _patch_embed_builder(interaction, self.builder)


class _EmbedColorModal(discord.ui.Modal, title="Definir Cor da Borda"):
    hex_color = discord.ui.TextInput(
        label="Cor em hexadecimal (sem #)",
        placeholder="Ex: 9B59B6",
        max_length=7,
        required=True,
    )

    def __init__(self, builder: _EmbedBuilderView) -> None:
        super().__init__()
        self.builder = builder
        self.hex_color.default = f"{builder.draft_color:06X}"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.hex_color.value.strip().lstrip("#")
        try:
            color = int(raw, 16)
        except ValueError:
            try:
                await interaction.response.send_message(
                    "Cor inválida. Use formato hexadecimal sem #, ex: `9B59B6`.", ephemeral=True,
                )
            except Exception:
                pass
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        self.builder.draft_color = color
        await _patch_embed_builder(interaction, self.builder)


# -- Separador (ephemeral, sub-view do builder de embed) ---------------------

class _EmbedSepTipoSelect(discord.ui.Select):
    def __init__(self, sep_view: "_EmbedSeparatorView") -> None:
        self._sv = sep_view
        options = [
            discord.SelectOption(
                label="Com linha",
                value="com_linha",
                description="Adiciona uma linha divisória visível",
                default=sep_view._has_line is True,
            ),
            discord.SelectOption(
                label="Sem linha",
                value="sem_linha",
                description="Apenas espaçamento, sem linha visível",
                default=sep_view._has_line is False,
            ),
        ]
        super().__init__(placeholder="Escolha o tipo do separador", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._has_line = (self.values[0] == "com_linha")
        await self._sv._refresh(interaction)


class _EmbedSepEspacoSelect(discord.ui.Select):
    def __init__(self, sep_view: "_EmbedSeparatorView") -> None:
        self._sv = sep_view
        options = [
            discord.SelectOption(
                label="Pequeno",
                value="1",
                description="Espaçamento reduzido entre blocos",
                default=sep_view._spacing == 1,
            ),
            discord.SelectOption(
                label="Grande",
                value="2",
                description="Espaçamento amplo entre blocos",
                default=sep_view._spacing == 2,
            ),
        ]
        super().__init__(placeholder="Escolha o tamanho do espaçamento", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._spacing = int(self.values[0])
        await self._sv._refresh(interaction)


class _EmbedSepConfirmButton(discord.ui.Button):
    def __init__(self, sep_view: "_EmbedSeparatorView") -> None:
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if self._sv._has_line is None:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Escolhe o **Tipo** antes de confirmar.", ephemeral=True,
                )
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        block = {
            "type": "separator",
            "has_line": self._sv._has_line,
            "spacing": self._sv._spacing,
        }
        blocks = self._sv.builder.draft_blocks
        idx = self._sv.edit_index
        if idx is not None and 0 <= idx < len(blocks):
            blocks[idx] = block
        else:
            blocks.append(block)

        try:
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

        await _patch_embed_builder(interaction, self._sv.builder)


class _EmbedSepCancelButton(discord.ui.Button):
    def __init__(self, sep_view: "_EmbedSeparatorView") -> None:
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        try:
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


class _EmbedSeparatorView(discord.ui.View):
    def __init__(self, builder: _EmbedBuilderView, *, edit_index: int | None = None) -> None:
        super().__init__(timeout=120)
        self.builder = builder
        self.edit_index = edit_index
        self._sep_msg_id: int | None = None

        if edit_index is not None:
            block = builder.draft_blocks[edit_index]
            self._has_line = block.get("has_line", False)
            self._spacing = block.get("spacing", 1)
        else:
            self._has_line = None
            self._spacing = 1

        self._build_items()

    def _build_items(self) -> None:
        self.clear_items()
        self.add_item(_EmbedSepTipoSelect(self))
        self.add_item(_EmbedSepEspacoSelect(self))
        self.add_item(_EmbedSepConfirmButton(self))
        self.add_item(_EmbedSepCancelButton(self))

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._build_items()
        try:
            await asyncio.wait_for(
                interaction.edit_original_response(
                    content=(
                        "### Configurar Separador\n"
                        "Escolha o tipo e o espaçamento do separador."
                    ),
                    view=self,
                ),
                timeout=5.0,
            )
            if self._sep_msg_id:
                interaction.client._connection.store_view(self, self._sep_msg_id)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


async def _open_embed_separator_view(
    interaction: discord.Interaction,
    builder: _EmbedBuilderView,
    edit_index: int | None = None,
) -> None:
    sep_view = _EmbedSeparatorView(builder, edit_index=edit_index)

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    try:
        msg = await asyncio.wait_for(
            interaction.followup.send(
                content=(
                    "### Configurar Separador\n"
                    "Escolha o tipo e o espaçamento do separador."
                ),
                view=sep_view,
                ephemeral=True,
                wait=True,
            ),
            timeout=6.0,
        )
        sep_view._sep_msg_id = msg.id
        interaction.client._connection.store_view(sep_view, msg.id)
    except (asyncio.TimeoutError, discord.HTTPException) as e:
        try:
            await interaction.followup.send(
                f"Não foi possível abrir o configurador do separador. ({e})",
                ephemeral=True,
            )
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Resetar Tudo
# ---------------------------------------------------------------------------

class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        confirm_view = _ConfirmResetView(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_message(
            "Tem certeza que deseja resetar **todas** as configurações deste módulo?",
            view=confirm_view,
            ephemeral=True,
        )


class _ConfirmResetView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message) -> None:
        super().__init__(timeout=60)
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    @discord.ui.button(label="Confirmar Reset", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        cfg = _cfg(self.bot, guild.id)

        old_channel_id = cfg.get("painel_channel_id")
        old_message_id = cfg.get("painel_message_id")
        if old_channel_id and old_message_id:
            channel = guild.get_channel(old_channel_id)
            if channel:
                route = Route(
                    "DELETE",
                    "/channels/{channel_id}/messages/{message_id}",
                    channel_id=channel.id,
                    message_id=old_message_id,
                )
                try:
                    await self.bot.http.request(route)
                except discord.HTTPException:
                    pass

        for key, value in DEFAULTS.items():
            cfg[key] = copy.deepcopy(value)
        _save(self.bot)

        await _refresh_main_panel(self.bot, guild, self.panel_message, self.owner_id)
        await interaction.edit_original_response(content="✅ Tudo foi resetado.", view=None)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(content="Operação cancelada.", view=None)


# ---------------------------------------------------------------------------
# Fluxo público — "Entrar Família" (pergunta motivo -> envia ficha ao canal de fichas)
# ---------------------------------------------------------------------------

class _FamiliaEntradaSelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild, families: dict[str, Any]) -> None:
        options = []
        for fam_id, fam in list(families.items())[:25]:
            owner = guild.get_member(fam.get("owner_id"))
            owner_name = owner.display_name if owner else f"ID {fam.get('owner_id')}"
            options.append(discord.SelectOption(label=f"Família de {owner_name}", value=fam_id))
        super().__init__(placeholder="Selecione a família...", options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        fam_id = self.values[0]
        await interaction.response.send_modal(_MotivoModal(fam_id))


class _EscolherFamiliaView(discord.ui.View):
    def __init__(self, guild: discord.Guild, families: dict[str, Any]) -> None:
        super().__init__(timeout=120)
        self.add_item(_FamiliaEntradaSelect(guild, families))


class _MotivoModal(discord.ui.Modal, title="Solicitação de Entrada"):
    motivo = discord.ui.TextInput(
        label="Motivo",
        style=discord.TextStyle.paragraph,
        max_length=500,
        required=True,
        placeholder="Por que você quer entrar nessa família?",
    )

    def __init__(self, fam_id: str) -> None:
        super().__init__()
        self.fam_id = fam_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        guild = interaction.guild
        cfg = _cfg(bot, guild.id)
        familias_cfg = _familias_cfg(bot, guild.id)
        fam = familias_cfg.get("families", {}).get(self.fam_id)

        if not fam:
            await interaction.response.send_message("Essa família não existe mais.", ephemeral=True)
            return

        canal_id = cfg.get("solicitacao_channel_id")
        canal = guild.get_channel(canal_id) if canal_id else None
        if not canal:
            await interaction.response.send_message(
                "O canal de solicitações não foi configurado. Avise um administrador.", ephemeral=True,
            )
            return

        role = guild.get_role(fam.get("role_id"))

        embed = discord.Embed(
            title="Nova Solicitação de Família",
            color=0x2B2D31,
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_thumbnail(url=interaction.user.display_avatar.url)
        embed.add_field(name="Usuário", value=f"{interaction.user.mention} (`{interaction.user.id}`)", inline=False)
        embed.add_field(name="Família (Cargo)", value=role.mention if role else "`Cargo removido`", inline=False)
        embed.add_field(name="Motivo", value=self.motivo.value, inline=False)
        embed.set_footer(text="Sistema VIP Família")

        ficha_view = discord.ui.View(timeout=None)
        ficha_view.add_item(
            discord.ui.Button(
                label="Aprovar",
                style=discord.ButtonStyle.success,
                custom_id=f"{CUSTOM_ID_PREFIX}:ficha:aprovar:{self.fam_id}:{interaction.user.id}",
            )
        )
        ficha_view.add_item(
            discord.ui.Button(
                label="Recusar",
                style=discord.ButtonStyle.danger,
                custom_id=f"{CUSTOM_ID_PREFIX}:ficha:recusar:{self.fam_id}:{interaction.user.id}",
            )
        )

        mentions = []
        owner = guild.get_member(fam.get("owner_id"))
        if owner:
            mentions.append(owner.mention)
        for rid in cfg.get("cargos_permitidos", []):
            r = guild.get_role(rid)
            if r:
                mentions.append(r.mention)
        content = " ".join(mentions) if mentions else None

        try:
            await canal.send(
                content=content,
                embed=embed,
                view=ficha_view,
                allowed_mentions=discord.AllowedMentions(roles=True, users=True),
            )
        except discord.HTTPException:
            await interaction.response.send_message(
                "Não consegui enviar sua solicitação. Avise um administrador.", ephemeral=True,
            )
            return

        await interaction.response.send_message("Sua solicitação foi enviada! Aguarde a aprovação.", ephemeral=True)


# ---------------------------------------------------------------------------
# Cog — comando de painel administrativo
# ---------------------------------------------------------------------------

class SolicitarFamiliaCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.hybrid_command(
        name="solicitarfamiliapainel",
        description="Abre o painel de configuração do sistema de Solicitar Entrada Família.",
    )
    @commands.guild_only()
    async def cmd_painel(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Sem permissão para usar este comando.", ephemeral=True)
            return
        embed, view = await build_panel(ctx.guild, self.bot, None, owner_id=ctx.author.id)
        await ctx.send(embed=embed, view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# Listener — trata TODAS as interações do módulo (custom_id "sef:...")
#
# Usamos on_interaction "cru" (em vez de discord.ui.View registrado) porque:
#   1. O painel público é enviado via HTTP puro (Components V2), então não existe
#      nenhum objeto discord.ui.View associado a ele.
#   2. Os botões de Aprovar/Recusar/Ticket precisam sobreviver a reinícios do bot
#      (uma solicitação pode ficar pendente por dias) — on_interaction sempre
#      dispara, mesmo sem view registrada.
# ---------------------------------------------------------------------------

class SolicitarFamiliaListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type != discord.InteractionType.component:
            return
        if interaction.guild is None:
            return

        data = interaction.data or {}
        custom_id = data.get("custom_id", "")
        if not custom_id.startswith(f"{CUSTOM_ID_PREFIX}:"):
            return

        if custom_id == f"{CUSTOM_ID_PREFIX}:menu:select":
            await self._handle_menu_select(interaction)
            return

        parts = custom_id.split(":")
        if len(parts) >= 3 and parts[1] == "ficha":
            await self._handle_ficha(interaction, parts)
            return
        if len(parts) >= 3 and parts[1] == "ticket":
            await self._handle_ticket(interaction, parts)
            return

    # -- Menu inicial (painel público) --------------------------------------

    async def _handle_menu_select(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get("values") or []
        if not values:
            return
        value = values[0]

        guild = interaction.guild
        bot = self.bot
        cfg = _cfg(bot, guild.id)

        if not cfg.get("enabled"):
            await interaction.response.send_message(
                "O sistema de solicitação está desativado no momento.", ephemeral=True,
            )
            return

        if value == "entrar":
            await self._handle_entrar(interaction, cfg)
        elif value == "criar":
            await self._handle_criar(interaction, cfg)

    async def _handle_entrar(self, interaction: discord.Interaction, cfg: dict[str, Any]) -> None:
        guild = interaction.guild
        familias_cfg = _familias_cfg(self.bot, guild.id)
        families = familias_cfg.get("families", {})

        if not families:
            await interaction.response.send_message("Nenhuma família disponível no momento.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Entrar em uma Família",
            description=(
                "Utilize o menu abaixo para solicitar entrada em uma das famílias "
                "disponíveis do servidor!\n\n"
                "Sua solicitação será encaminhada diretamente para os **Donos e Representantes** "
                "da respectiva família para aprovação."
            ),
            color=0x9B59B6,
        )
        embed.set_footer(text="Sistema VIP Família")

        view = _EscolherFamiliaView(guild, families)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    async def _handle_criar(self, interaction: discord.Interaction, cfg: dict[str, Any]) -> None:
        guild = interaction.guild
        bot = self.bot
        familias_cfg = _familias_cfg(bot, guild.id)

        for fam in familias_cfg.get("families", {}).values():
            if fam.get("owner_id") == interaction.user.id:
                await interaction.response.send_message("Você já possui uma família.", ephemeral=True)
                return

        await interaction.response.defer(ephemeral=True)

        category_id = cfg.get("ticket_category_id")
        category = guild.get_channel(category_id) if category_id else None
        if not isinstance(category, discord.CategoryChannel):
            category = None

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True),
        }
        permitidos_roles = []
        for rid in cfg.get("cargos_permitidos", []):
            role = guild.get_role(rid)
            if role:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
                permitidos_roles.append(role)

        try:
            channel = await guild.create_text_channel(
                name=f"ticket-{interaction.user.name}"[:100],
                category=category,
                overwrites=overwrites,
                reason=f"Ticket de criação de família — {interaction.user}",
            )
        except discord.Forbidden:
            await interaction.followup.send("Não tenho permissão para criar canais.", ephemeral=True)
            return

        mentions = [interaction.user.mention] + [r.mention for r in permitidos_roles]

        embed = discord.Embed(
            description=(
                f"Olá {interaction.user.mention}, seu ticket foi aberto com sucesso.\n\n"
                "**Próximo passo**\nAguarde os responsáveis para continuar o processo da criação de família."
            ),
            color=0x2B2D31,
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_footer(text="Sistema VIP Família")

        ticket_view = discord.ui.View(timeout=None)
        ticket_view.add_item(
            discord.ui.Button(label="Adicionar membro", style=discord.ButtonStyle.secondary, custom_id=f"{CUSTOM_ID_PREFIX}:ticket:add")
        )
        ticket_view.add_item(
            discord.ui.Button(label="Remover membro", style=discord.ButtonStyle.secondary, custom_id=f"{CUSTOM_ID_PREFIX}:ticket:remove")
        )
        ticket_view.add_item(
            discord.ui.Button(label="Fechar ticket", style=discord.ButtonStyle.danger, custom_id=f"{CUSTOM_ID_PREFIX}:ticket:close")
        )

        try:
            await channel.send(
                content=" ".join(mentions),
                embed=embed,
                view=ticket_view,
                allowed_mentions=discord.AllowedMentions(users=True, roles=True),
            )
        except discord.HTTPException:
            pass

        await interaction.followup.send(f"Seu ticket foi criado: {channel.mention}", ephemeral=True)

    # -- Ficha de solicitação (Aprovar / Recusar) ----------------------------

    async def _handle_ficha(self, interaction: discord.Interaction, parts: list[str]) -> None:
        # parts = ["sef", "ficha", "aprovar"|"recusar", fam_id, requester_id]
        if len(parts) < 5:
            return
        acao, fam_id, requester_id_raw = parts[2], parts[3], parts[4]
        try:
            requester_id = int(requester_id_raw)
        except ValueError:
            return

        guild = interaction.guild
        bot = self.bot
        cfg = _cfg(bot, guild.id)
        familias_cfg = _familias_cfg(bot, guild.id)
        fam = familias_cfg.get("families", {}).get(fam_id)

        member = interaction.user
        if not isinstance(member, discord.Member):
            return

        if not fam:
            await interaction.response.send_message("Essa família não existe mais.", ephemeral=True)
            return

        if not _pode_aprovar(member, cfg, fam):
            await interaction.response.send_message(
                "Você não tem permissão para aprovar/recusar essa solicitação.", ephemeral=True,
            )
            return

        requester = guild.get_member(requester_id)

        if acao == "aprovar":
            role = guild.get_role(fam.get("role_id"))
            if requester and role:
                try:
                    await requester.add_roles(role, reason=f"Solicitação aprovada por {member}")
                except discord.Forbidden:
                    await interaction.response.send_message(
                        "Não tenho permissão para adicionar o cargo dessa família.", ephemeral=True,
                    )
                    return
            resultado_txt = f"✅ Aprovado por {member.mention}"
            cor = 0x248046
        elif acao == "recusar":
            resultado_txt = f"❌ Recusado por {member.mention}"
            cor = 0xED4245
        else:
            return

        if interaction.message and interaction.message.embeds:
            embed = interaction.message.embeds[0]
            embed.colour = cor
            embed.add_field(name="Resultado", value=resultado_txt, inline=False)
            await interaction.response.edit_message(embed=embed, view=None)
        else:
            await interaction.response.edit_message(view=None)

        if requester:
            try:
                aviso = discord.Embed(
                    description=(
                        f"Sua solicitação de entrada foi "
                        f"{'aprovada' if acao == 'aprovar' else 'recusada'} por {member.mention}."
                    ),
                    color=cor,
                )
                await requester.send(embed=aviso)
            except Exception:
                pass

    # -- Botões do ticket (Adicionar / Remover / Fechar) ---------------------

    async def _handle_ticket(self, interaction: discord.Interaction, parts: list[str]) -> None:
        # parts = ["sef", "ticket", "add"|"remove"|"close"]
        if len(parts) < 3:
            return
        acao = parts[2]

        guild = interaction.guild
        bot = self.bot
        cfg = _cfg(bot, guild.id)
        member = interaction.user
        if not isinstance(member, discord.Member):
            return

        if not _pode_aprovar(member, cfg, None):
            await interaction.response.send_message("Você não tem permissão para usar esse botão.", ephemeral=True)
            return

        if acao == "close":
            await interaction.response.send_message("Fechando o ticket em 5 segundos...", ephemeral=True)
            await asyncio.sleep(5)
            try:
                await interaction.channel.delete(reason=f"Ticket fechado por {member}")
            except discord.HTTPException:
                pass
            return

        if acao not in ("add", "remove"):
            return

        label = "adicionar" if acao == "add" else "remover"
        await interaction.response.send_message(
            f"Mencione o membro que deseja {label} do ticket. Você tem 30 segundos.", ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == member.id and m.channel.id == interaction.channel_id

        try:
            msg = await bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        alvo = msg.mentions[0] if msg.mentions else None
        try:
            await msg.delete()
        except Exception:
            pass

        if not alvo:
            await interaction.followup.send("Mencione um membro válido.", ephemeral=True)
            return

        try:
            if acao == "add":
                await interaction.channel.set_permissions(alvo, view_channel=True, send_messages=True)
                await interaction.followup.send(f"{alvo.mention} foi adicionado ao ticket.", ephemeral=True)
            else:
                await interaction.channel.set_permissions(alvo, overwrite=None)
                await interaction.followup.send(f"{alvo.mention} foi removido do ticket.", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send("Sem permissão para alterar as permissões do canal.", ephemeral=True)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(SolicitarFamiliaCog(bot))
    await bot.add_cog(SolicitarFamiliaListener(bot))