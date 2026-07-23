from __future__ import annotations

import asyncio
import copy
import os
import shutil
import tempfile
import uuid
from datetime import datetime, timezone

import discord
from discord.ext import commands
from discord.http import Route

from bot.utils.panels import SectionConfigView

# ===========================================================================
# Metadados do modulo
# ===========================================================================

MENU_INFO = {"name": "Conversor/Extrator/Editor", "description": "Conversor de video/audio/imagem para os membros"}

SECTION = "central_gifs"
TITLE = "Central de Gifs"
DESCRIPTION = (
    "O canal da embed e onde sera enviado a mensagem do conversor.\n"
    "Cargo sem limite e o cargo que podera usar o conversor sem limites. **Sete o cargo de booster**\n"
    "O banner personalizado e o banner que sera enviado na embed do conversor."
)

DEFAULTS: dict = {
    "canal_embed_id": None,
    "cargo_sem_limite_id": None,
    "banner_url": None,
    "embed": {"blocks": [], "color": 0x8B5CF6},
    "usos": {},   # "{user_id}:{YYYY-MM-DD}" -> quantidade usada no dia
}

_COR_PAINEL = 0x8B5CF6
_LIMITE_DIARIO_PADRAO = 3
_TEMPO_AUTO_DELETE = 300     # 5 minutos
_TEMPO_APOS_USO = 15         # segundos apos concluir a conversao
_TAMANHO_MAX_MB = 10

_TOOLS = {
    "video_gif": {
        "label": "Conversor de Videos",
        "blurb": "Converte um video em GIF animado.",
        "titulo_tutorial": "Tutoriais - Conversor de Video",
        "formatos": (".mp4", ".mov", ".wmv", ".flv"),
        "passos": [
            "Clique no botao abaixo para iniciar a conversao.",
            "Certifique-se de que o tamanho do arquivo nao exceda 10MB.",
            "Os formatos de arquivo aceites sao: `.mp4`, `.wmv`, `.flv` e `.mov`",
        ],
    },
    "audio": {
        "label": "Extrator de Audio",
        "blurb": "Extrai apenas o audio de um video, em MP3.",
        "titulo_tutorial": "Tutoriais - Extrator de Audio",
        "formatos": (".mp4", ".mov", ".wmv", ".flv", ".mkv"),
        "passos": [
            "Clique no botao abaixo para iniciar a extracao.",
            "Certifique-se de que o tamanho do arquivo nao exceda 10MB.",
            "Os formatos de arquivo aceites sao: `.mp4`, `.wmv`, `.flv`, `.mkv` e `.mov`",
        ],
    },
    "pb": {
        "label": "Preto e Branco",
        "blurb": "Aplica um filtro preto e branco numa imagem.",
        "titulo_tutorial": "Tutoriais - Filtro Preto e Branco",
        "formatos": (".png", ".jpg", ".jpeg", ".webp"),
        "passos": [
            "Clique no botao abaixo para iniciar o filtro.",
            "Certifique-se de que o tamanho do arquivo nao exceda 10MB.",
            "Os formatos de arquivo aceites sao: `.png`, `.jpg`, `.jpeg` e `.webp`",
        ],
    },
    "compressor": {
        "label": "Compressor",
        "blurb": "Reduz o tamanho de um ficheiro audiovisual (resolucao, fps e bitrate).",
        "titulo_tutorial": "Tutoriais - Compressor",
        "formatos": (".mp4", ".mov", ".wmv", ".flv", ".mkv", ".mp3", ".wav"),
        "passos": [
            "Clique no botao abaixo para iniciar a compressao.",
            "Certifique-se de que o tamanho do arquivo nao exceda 10MB.",
            "Os formatos de arquivo aceites sao: `.mp4`, `.mov`, `.flv`, `.mkv`, `.mp3` e `.wav`",
        ],
    },
}

_BLOCK_TYPE_LABELS = {"section": "Texto / Secao", "gallery": "Galeria", "separator": "Separador"}


# ===========================================================================
# Helpers gerais
# ===========================================================================

def _cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    section = full.setdefault(SECTION, {})
    merged = copy.deepcopy(DEFAULTS)
    merged.update(section)
    merged["embed"] = {**copy.deepcopy(DEFAULTS["embed"]), **(section.get("embed") or {})}
    full[SECTION] = merged
    return merged


async def _save(bot, guild_id: int) -> None:
    full_config = bot.get_guild_config(guild_id)
    try:
        result = bot.save_guild_config(guild_id, full_config)
        if hasattr(result, "__await__"):
            await result
    except TypeError:
        try:
            result = bot.save_guild_config(guild_id)
            if hasattr(result, "__await__"):
                await result
        except TypeError:
            result = bot.save_guild_config()
            if hasattr(result, "__await__"):
                await result


def _info_embed(text: str, *, title: str | None = None, color: int = _COR_PAINEL) -> discord.Embed:
    embed = discord.Embed(description=text, color=color)
    if title:
        embed.title = title
    return embed


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    return interaction.user.id == owner_id


def _find_guild_id(bot, owner_id: int) -> int | None:
    """Encontra o servidor do painel a partir do dono (owner_id), sem depender
    de nenhum atributo customizado no bot."""
    for guild in bot.guilds:
        if guild.get_member(owner_id) is not None:
            return guild.id
    return None


def _fmt_canal(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "`Nao definido.`"
    ch = guild.get_channel(channel_id)
    return ch.mention if ch else "`Canal removido.`"


def _fmt_cargo(guild: discord.Guild, role_id: int | None) -> str:
    if not role_id:
        return "`Nenhum`"
    role = guild.get_role(role_id)
    return role.mention if role else "`Cargo removido`"


def _fmt_banner(banner_url: str | None) -> str:
    return "`Nenhum`" if not banner_url else "[Ver banner](%s)" % banner_url


# ===========================================================================
# build_panel — embed principal (igual ao print anexado)
# ===========================================================================

async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = _cfg(bot, guild.id)

    embed = discord.Embed(color=_COR_PAINEL)
    embed.set_author(
        name=f"Central de Gifs - {guild.name}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )

    info_txt = (
        f"Canal da Embed {_fmt_canal(guild, cfg.get('canal_embed_id'))}\n"
        f"Cargo sem Limite: {_fmt_cargo(guild, cfg.get('cargo_sem_limite_id'))}\n"
        f"Banner Personalizado: {_fmt_banner(cfg.get('banner_url'))}"
    )
    embed.add_field(name="\u2139\ufe0f Informacoes", value=info_txt, inline=False)
    embed.add_field(name="\U0001f464 Observacoes", value=DESCRIPTION, inline=False)

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    embed.set_footer(
        text=f"{guild.name} \u00a9 \u2022 Hoje as {datetime.now().strftime('%H:%M')}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ===========================================================================
# ConfigView principal
# ===========================================================================

class ConfigView(SectionConfigView):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            section=SECTION,
            title=TITLE,
            description=DESCRIPTION,
            defaults=DEFAULTS,
        )
        self._setup_items()

    def _setup_items(self) -> None:
        to_keep = []
        for item in self.children:
            cls_name = type(item).__name__
            if cls_name in ("BackToModuleButton", "HomeButton"):
                to_keep.append(item)

        self.clear_items()

        for item in to_keep:
            if type(item).__name__ == "BackToModuleButton":
                self.add_item(item)

        self.add_item(_BtnCanalEmbed(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnCargoSemLimite(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnBannerPersonalizado(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnEditarEmbed(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnResetarTudo(self.bot, self.owner_id, self.module_slug))

        for item in to_keep:
            if type(item).__name__ == "HomeButton":
                self.add_item(item)


async def _refresh_panel_message(interaction: discord.Interaction, bot, owner_id: int, module_slug: str) -> None:
    try:
        guild = interaction.guild
        full_config = bot.get_guild_config(guild.id)
        embed = await build_panel(guild, bot, full_config)
        view = ConfigView(bot, owner_id, module_slug)
        original = interaction.message
        if original is not None and original.author.id == bot.user.id:
            await original.edit(embed=embed, view=view)
    except Exception:
        pass


# ===========================================================================
# Botao: Canal Embed
# ===========================================================================

class _CanalEmbedSelect(discord.ui.ChannelSelect):
    def __init__(self):
        super().__init__(placeholder="Selecione o canal da embed...", channel_types=[discord.ChannelType.text], row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _CanalEmbedView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        cfg["canal_embed_id"] = self.values[0].id
        await _save(view.bot, guild.id)
        await interaction.response.edit_message(
            embed=_info_embed(f"Canal da embed definido para {self.values[0].mention}.", title="Canal Embed"), view=None
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _CanalEmbedView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_CanalEmbedSelect())


class _BtnCanalEmbed(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Canal Embed", style=discord.ButtonStyle.secondary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = _CanalEmbedView(self._bot, self._owner_id, self._module_slug)
        await interaction.response.send_message(
            embed=_info_embed("Selecione o canal onde a embed do conversor sera enviada:", title="Canal Embed"),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Botao: Cargo sem Limite
# ===========================================================================

class _CargoSemLimiteSelect(discord.ui.RoleSelect):
    def __init__(self):
        super().__init__(placeholder="Selecione o cargo sem limite...", row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _CargoSemLimiteView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        cfg["cargo_sem_limite_id"] = self.values[0].id
        await _save(view.bot, guild.id)
        await interaction.response.edit_message(
            embed=_info_embed(f"Cargo sem limite definido para {self.values[0].mention}.", title="Cargo sem Limite"),
            view=None,
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _CargoSemLimiteView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_CargoSemLimiteSelect())


class _BtnCargoSemLimite(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Cargo sem Limite", style=discord.ButtonStyle.secondary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = _CargoSemLimiteView(self._bot, self._owner_id, self._module_slug)
        await interaction.response.send_message(
            embed=_info_embed(
                f"Selecione o cargo que podera usar o conversor sem limite diario "
                f"(padrao: {_LIMITE_DIARIO_PADRAO}x/dia). Sugestao: o cargo de booster.",
                title="Cargo sem Limite",
            ),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Botao: Banner Personalizado
# ===========================================================================

class _BannerModal(discord.ui.Modal, title="Banner Personalizado"):
    url = discord.ui.TextInput(
        label="URL da imagem", required=True, max_length=512, placeholder="https://exemplo.com/banner.png"
    )

    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__()
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        cfg["banner_url"] = self.url.value.strip()
        await _save(self._bot, guild.id)
        await interaction.response.send_message(embed=_info_embed("Banner personalizado atualizado!"), ephemeral=True)
        await _refresh_panel_message(interaction, self._bot, self._owner_id, self._module_slug)


class _BtnBannerPersonalizado(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Banner Personalizado", style=discord.ButtonStyle.secondary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        await interaction.response.send_modal(_BannerModal(self._bot, self._owner_id, self._module_slug))


# ===========================================================================
# Botao: Resetar Tudo
# ===========================================================================

class _ResetConfirmButton(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Confirmar Reset", style=discord.ButtonStyle.danger, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        full_config[SECTION] = copy.deepcopy(DEFAULTS)
        await _save(self._bot, guild.id)
        await interaction.response.edit_message(embed=_info_embed("Central de Gifs restaurada para o padrao."), view=None)
        await _refresh_panel_message(interaction, self._bot, self._owner_id, self._module_slug)


class _ResetCancelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(embed=_info_embed("Reset cancelado."), view=None)


class _BtnResetarTudo(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=1)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = discord.ui.View(timeout=60)
        view.add_item(_ResetConfirmButton(self._bot, self._owner_id, self._module_slug))
        view.add_item(_ResetCancelButton())
        await interaction.response.send_message(
            embed=_info_embed(
                "Tem certeza que deseja restaurar a Central de Gifs? Isso remove o canal, o cargo, "
                "o banner e a embed configurados.",
                title="Resetar Tudo",
                color=0xE74C3C,
            ),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# HTTP helpers — followups ephemeral (builder) e mensagens de canal (V2 cru)
# ===========================================================================

async def _http_post_followup(bot, interaction: discord.Interaction, payload: dict) -> dict:
    route = Route(
        "POST", "/webhooks/{application_id}/{interaction_token}",
        application_id=bot.application_id, interaction_token=interaction.token,
    )
    return await bot.http.request(route, json=payload)


async def _http_patch_followup(bot, interaction: discord.Interaction, message_id: int, payload: dict) -> dict:
    route = Route(
        "PATCH", "/webhooks/{application_id}/{interaction_token}/messages/{message_id}",
        application_id=bot.application_id, interaction_token=interaction.token, message_id=message_id,
    )
    return await bot.http.request(route, json=payload)


async def _http_post_channel(bot, channel_id: int, payload: dict) -> dict:
    route = Route("POST", "/channels/{channel_id}/messages", channel_id=channel_id)
    return await bot.http.request(route, json=payload)


# ===========================================================================
# Components V2 — embed do conversor (Editar Embed)
# ===========================================================================

_EMPTY_PREVIEW_DESC = "*Adicione um item para comecar a montar a embed do conversor.*"


def _build_v2_components(embed_cfg: dict) -> list:
    components: list = []
    for block in embed_cfg.get("blocks", []):
        btype = block.get("type")

        if btype == "section":
            text = block.get("text", "")
            image_url = (block.get("image_url") or "").strip()
            button_label = (block.get("button_label") or "").strip()
            button_url = (block.get("button_url") or "").strip()

            if button_label and button_url:
                components.append({
                    "type": 9,
                    "components": [{"type": 10, "content": text}],
                    "accessory": {"type": 2, "style": 5, "label": button_label[:80], "url": button_url},
                })
            elif image_url:
                components.append({
                    "type": 9,
                    "components": [{"type": 10, "content": text}],
                    "accessory": {"type": 11, "media": {"url": image_url}},
                })
            else:
                # Sem imagem nem botao: um Section exige "accessory" sempre,
                # entao um TextDisplay solto (sem Section) e o correto aqui.
                components.append({"type": 10, "content": text})

        elif btype == "gallery":
            images = block.get("images", [])
            if images:
                components.append({"type": 12, "items": [{"media": {"url": u}} for u in images[:10]]})

        elif btype == "separator":
            components.append({
                "type": 14,
                "divider": block.get("has_line", False),
                "spacing": block.get("spacing", 1),
            })

    # Dropdown predefinido das 4 ferramentas — faz sempre parte do preview /
    # embed final, independente dos blocos que o admin adicionou.
    components.append({"type": 14, "divider": True, "spacing": 1})
    components.append({
        "type": 1,
        "components": [{
            "type": 3,
            "custom_id": "conv_tool_select",
            "placeholder": "Escolha uma ferramenta...",
            "min_values": 1,
            "max_values": 1,
            "options": [
                {"label": tool["label"], "value": key, "description": tool["blurb"][:100]}
                for key, tool in _TOOLS.items()
            ],
        }],
    })

    return components


def _view_to_components(view: discord.ui.View) -> list:
    """Converte os itens de uma discord.ui.View (Select/Button) para o formato
    cru de Action Rows, para poderem ser incluidos numa mensagem Components V2
    enviada via HTTP direto (fora do fluxo normal view=... do discord.py)."""
    rows: dict[int, list] = {}
    for item in view.children:
        row = item.row if item.row is not None else 0
        rows.setdefault(row, []).append(item)

    action_rows = []
    for row_idx in sorted(rows.keys()):
        row_components = []
        for item in rows[row_idx]:
            if isinstance(item, discord.ui.Button):
                comp: dict = {
                    "type": 2,
                    "style": int(item.style.value),
                    "label": item.label,
                    "disabled": item.disabled,
                }
                if item.style == discord.ButtonStyle.link:
                    comp["url"] = item.url
                else:
                    comp["custom_id"] = item.custom_id
                if item.emoji:
                    comp["emoji"] = {"name": str(item.emoji)}
                row_components.append(comp)
            elif isinstance(item, discord.ui.Select):
                comp = {
                    "type": 3,
                    "custom_id": item.custom_id,
                    "placeholder": item.placeholder,
                    "min_values": item.min_values,
                    "max_values": item.max_values,
                    "disabled": item.disabled,
                    "options": [
                        {
                            "label": opt.label,
                            "value": opt.value,
                            "description": opt.description,
                            "default": opt.default,
                        }
                        for opt in item.options
                    ],
                }
                row_components.append(comp)
        if row_components:
            action_rows.append({"type": 1, "components": row_components})
    return action_rows


def _builder_payload(embed_cfg: dict, banner_url: str | None, builder_view: discord.ui.View | None = None) -> dict:
    preview_inner = _build_v2_components(embed_cfg)
    color = embed_cfg.get("color")

    header: list = []
    if builder_view is not None:
        header.append({"type": 10, "content": "## Preview da Embed do Conversor (V2)"})
        if not embed_cfg.get("blocks"):
            header.append({"type": 14, "divider": False, "spacing": 1})
            header.append({"type": 10, "content": _EMPTY_PREVIEW_DESC})

    components = header + preview_inner
    if banner_url:
        components.append({"type": 12, "items": [{"media": {"url": banner_url}}]})

    container: dict = {"type": 17, "components": components}
    if color is not None:
        container["accent_color"] = color

    outer: list = [container]
    if builder_view is not None:
        outer.append({"type": 14, "divider": True, "spacing": 1})
        outer.extend(_view_to_components(builder_view))

    return {"components": outer, "flags": 1 << 15, "embeds": [], "attachments": [], "content": ""}


class EmbedBuilderView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, guild: discord.Guild):
        super().__init__(timeout=600)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild = guild
        cfg = _cfg(bot, guild.id)
        self.embed_cfg: dict = copy.deepcopy(cfg.get("embed", DEFAULTS["embed"]))
        self.message_id: int | None = None
        self._add_items()

    def _add_items(self) -> None:
        self.add_item(_AddItemSelect(self))
        self.add_item(_EditItemSelect(self))
        self.add_item(_ColorButton(self))
        self.add_item(_EnviarButton(self))
        self.add_item(_SalvarButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()

    def _check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id


async def _open_builder(interaction: discord.Interaction, builder: EmbedBuilderView) -> None:
    payload = _builder_payload(builder.embed_cfg, _cfg(builder.bot, builder.guild.id).get("banner_url"), builder)
    data = await _http_post_followup(builder.bot, interaction, payload)
    if data and data.get("id"):
        try:
            builder.message_id = int(data["id"])
            interaction.client._connection.store_view(builder, builder.message_id)
        except (KeyError, ValueError, AttributeError):
            pass
    else:
        try:
            await interaction.followup.send("Nao foi possivel abrir o editor. Tente novamente.", ephemeral=True)
        except Exception:
            pass


async def _patch_builder(interaction: discord.Interaction, builder: EmbedBuilderView) -> None:
    builder.rebuild()
    payload = _builder_payload(builder.embed_cfg, _cfg(builder.bot, builder.guild.id).get("banner_url"), builder)

    if not interaction.response.is_done():
        try:
            await interaction.response.defer()
        except discord.HTTPException:
            pass

    if builder.message_id:
        await _http_patch_followup(builder.bot, interaction, builder.message_id, payload)
        try:
            interaction.client._connection.store_view(builder, builder.message_id)
        except Exception:
            pass


class _AddItemSelect(discord.ui.Select):
    def __init__(self, builder: EmbedBuilderView):
        options = [
            discord.SelectOption(label="Texto / Secao", value="section", description="Texto com imagem e/ou botao de link opcional"),
            discord.SelectOption(label="Galeria", value="gallery", description="Imagem grande acima ou abaixo do texto"),
            discord.SelectOption(label="Separador", value="separator", description="Linha ou espaco entre blocos"),
            discord.SelectOption(label="Resetar Tudo", value="reset", description="Remove todos os blocos"),
        ]
        super().__init__(placeholder="Adicionar item", options=options, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        value = self.values[0]
        if value == "reset":
            self.builder.embed_cfg["blocks"] = []
            await _patch_builder(interaction, self.builder)
        elif value == "section":
            await interaction.response.send_modal(_SectionModal(self.builder))
        elif value == "gallery":
            await interaction.response.send_modal(_GalleryModal(self.builder))
        elif value == "separator":
            await _open_separator_view(interaction, self.builder)


class _SectionModal(discord.ui.Modal, title="Adicionar Texto / Secao"):
    image_url = discord.ui.TextInput(
        label="URL da imagem (opcional)", required=False, max_length=512,
        placeholder="https://exemplo.com/banner.png",
    )
    text = discord.ui.TextInput(
        label="Texto (suporta markdown do Discord)", style=discord.TextStyle.paragraph,
        required=True, max_length=2000, placeholder="Use {prize}, {channel}, {seconds}",
    )
    button_label = discord.ui.TextInput(
        label="Texto do botao (opcional)", required=False, max_length=80, placeholder="Ex: Ver Regras",
    )
    button_url = discord.ui.TextInput(
        label="URL do botao (opcional)", required=False, max_length=512, placeholder="https://exemplo.com",
    )

    def __init__(self, builder: EmbedBuilderView, *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.embed_cfg["blocks"][edit_index]
            self.image_url.default = b.get("image_url", "")
            self.text.default = b.get("text", "")
            self.button_label.default = b.get("button_label", "")
            self.button_url.default = b.get("button_url", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        block = {
            "type": "section",
            "image_url": self.image_url.value.strip(),
            "text": self.text.value,
            "button_label": self.button_label.value.strip(),
            "button_url": self.button_url.value.strip(),
        }
        blocks = self.builder.embed_cfg.setdefault("blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_builder(interaction, self.builder)


class _GalleryModal(discord.ui.Modal, title="Galeria de Imagens"):
    links = discord.ui.TextInput(
        label="Links de imagens (um por linha)", style=discord.TextStyle.paragraph,
        required=True, max_length=4000,
        placeholder="https://exemplo.com/imagem1.png\nhttps://exemplo.com/imagem2.png",
    )
    posicao = discord.ui.TextInput(
        label="Posicao da galeria  [topo / rodape]", required=True, max_length=10,
        placeholder="topo  ou  rodape", default="topo",
    )

    def __init__(self, builder: EmbedBuilderView, *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.embed_cfg["blocks"][edit_index]
            imgs = block.get("images", [])
            if imgs:
                self.links.default = "\n".join(imgs[:10])
            current_pos = block.get("position", "header")
            self.posicao.default = "topo" if current_pos == "header" else "rodape"

    @staticmethod
    def _parse_position(raw: str) -> str:
        val = raw.strip().lower()
        if val in ("rodape", "footer", "r", "baixo", "abaixo"):
            return "footer"
        return "header"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw_links = self.links.value or ""
        urls = [u.strip() for u in raw_links.strip().splitlines() if u.strip()][:10]
        if not urls:
            await interaction.response.send_message(
                "Nenhum link valido fornecido. Adiciona pelo menos um URL de imagem.", ephemeral=True
            )
            return
        block = {"type": "gallery", "images": urls, "position": self._parse_position(self.posicao.value)}
        blocks = self.builder.embed_cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_builder(interaction, self.builder)


class _EditItemSelect(discord.ui.Select):
    def __init__(self, builder: EmbedBuilderView):
        blocks = builder.embed_cfg.get("blocks", [])
        options = []
        for i, block in enumerate(blocks):
            btype = block.get("type", "")
            label = _BLOCK_TYPE_LABELS.get(btype, btype)
            if btype == "section":
                has_img = "img " if (block.get("image_url") or "").strip() else ""
                txt = (block.get("text", "") or "-")[:35]
                desc = f"{has_img}{txt}".strip()
            elif btype == "gallery":
                n = len(block.get("images", []))
                pos = "topo" if block.get("position", "header") == "header" else "rodape"
                desc = f"{n} imagem(ns) - {pos}"
            else:
                desc = "com linha" if block.get("has_line") else "sem linha"
            options.append(discord.SelectOption(label=f"[{i + 1}] {label}", value=str(i), description=(desc[:50] if desc else "Clica para editar")))
        disabled = not options
        if disabled:
            options = [discord.SelectOption(label="Nenhum item adicionado", value="_none")]
        super().__init__(placeholder="Editar item", options=options, disabled=disabled, row=1)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        if self.values[0] == "_none":
            await interaction.response.defer()
            return

        idx = int(self.values[0])
        block = self.builder.embed_cfg["blocks"][idx]
        btype = block.get("type")

        if btype == "section":
            await interaction.response.send_modal(_SectionModal(self.builder, edit_index=idx))
        elif btype == "gallery":
            await interaction.response.send_modal(_GalleryModal(self.builder, edit_index=idx))
        elif btype == "separator":
            await _open_separator_view(interaction, self.builder, edit_index=idx)


class _ColorButton(discord.ui.Button):
    def __init__(self, builder: EmbedBuilderView):
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.send_modal(_ColorModal(self.builder))


class _ColorModal(discord.ui.Modal, title="Definir Cor da Borda"):
    hex_color = discord.ui.TextInput(label="Cor em hexadecimal (sem #)", placeholder="Ex: 8B5CF6", max_length=7, required=True)

    def __init__(self, builder: EmbedBuilderView):
        super().__init__()
        self.builder = builder
        self.hex_color.default = hex(builder.embed_cfg.get("color", 0x8B5CF6))[2:].upper()

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.hex_color.value.strip().lstrip("#")
        try:
            color = int(raw, 16)
        except ValueError:
            await interaction.response.send_message(embed=_info_embed("Cor invalida."), ephemeral=True)
            return
        self.builder.embed_cfg["color"] = color
        await _patch_builder(interaction, self.builder)


class _EnviarButton(discord.ui.Button):
    def __init__(self, builder: EmbedBuilderView):
        super().__init__(label="Enviar", style=discord.ButtonStyle.primary, row=3)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        cfg = _cfg(self.builder.bot, self.builder.guild.id)
        canal = self.builder.guild.get_channel(cfg.get("canal_embed_id")) if cfg.get("canal_embed_id") else None
        if canal is None:
            await interaction.response.send_message(
                embed=_info_embed("Nenhum canal definido. Usa 'Canal Embed' no painel principal primeiro."), ephemeral=True
            )
            return

        if not self.builder.embed_cfg.get("blocks"):
            await interaction.response.send_message(embed=_info_embed("Adiciona pelo menos um item antes de enviar."), ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        payload = _builder_payload(self.builder.embed_cfg, cfg.get("banner_url"))
        try:
            await _http_post_channel(self.builder.bot, canal.id, payload)
        except discord.HTTPException:
            await interaction.followup.send(embed=_info_embed("Nao foi possivel enviar a embed."), ephemeral=True)
            return
        await interaction.followup.send(embed=_info_embed(f"Embed enviada em {canal.mention}!"), ephemeral=True)


class _SalvarButton(discord.ui.Button):
    def __init__(self, builder: EmbedBuilderView):
        super().__init__(label="Salvar", style=discord.ButtonStyle.success, row=3)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        if not interaction.response.is_done():
            await interaction.response.defer()

        cfg = _cfg(self.builder.bot, self.builder.guild.id)
        cfg["embed"] = copy.deepcopy(self.builder.embed_cfg)
        await _save(self.builder.bot, self.builder.guild.id)

        try:
            await interaction.followup.send(embed=_info_embed("Embed do conversor guardada com sucesso!"), ephemeral=True)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Separador
# ---------------------------------------------------------------------------

class _SepTipoSelect(discord.ui.Select):
    def __init__(self, sep_view: "_SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(label="Com linha", value="com_linha", default=sep_view._has_line is True),
            discord.SelectOption(label="Sem linha", value="sem_linha", default=sep_view._has_line is False),
        ]
        super().__init__(placeholder="Escolha o tipo do separador", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        self._sv._has_line = (self.values[0] == "com_linha")
        await self._sv._refresh(interaction)


class _SepEspacoSelect(discord.ui.Select):
    def __init__(self, sep_view: "_SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(label="Pequeno", value="1", default=sep_view._spacing == 1),
            discord.SelectOption(label="Grande", value="2", default=sep_view._spacing == 2),
        ]
        super().__init__(placeholder="Escolha o espacamento", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        self._sv._spacing = int(self.values[0])
        await self._sv._refresh(interaction)


class _SepConfirmButton(discord.ui.Button):
    def __init__(self, sep_view: "_SeparatorView"):
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if self._sv._has_line is None:
            await interaction.response.send_message(embed=_info_embed("Escolhe o tipo antes de confirmar."), ephemeral=True)
            return
        block = {"type": "separator", "has_line": self._sv._has_line, "spacing": self._sv._spacing}
        blocks = self._sv.builder.embed_cfg.setdefault("blocks", [])
        idx = self._sv.edit_index
        if idx is not None and 0 <= idx < len(blocks):
            blocks[idx] = block
        else:
            blocks.append(block)
        await interaction.response.defer()
        try:
            await interaction.delete_original_response()
        except discord.HTTPException:
            pass
        await _patch_builder(interaction, self._sv.builder)


class _SepCancelButton(discord.ui.Button):
    def __init__(self, sep_view: "_SeparatorView"):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            await interaction.delete_original_response()
        except discord.HTTPException:
            pass


class _SeparatorView(discord.ui.View):
    def __init__(self, builder: EmbedBuilderView, *, edit_index: int | None = None):
        super().__init__(timeout=120)
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.embed_cfg["blocks"][edit_index]
            self._has_line = block.get("has_line", False)
            self._spacing = block.get("spacing", 1)
        else:
            self._has_line = None
            self._spacing = 1
        self._build_items()

    def _build_items(self) -> None:
        self.clear_items()
        self.add_item(_SepTipoSelect(self))
        self.add_item(_SepEspacoSelect(self))
        self.add_item(_SepConfirmButton(self))
        self.add_item(_SepCancelButton(self))

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._build_items()
        await interaction.response.edit_message(content="### Configurar Separador\nEscolha o tipo e o espacamento.", view=self)


async def _open_separator_view(interaction: discord.Interaction, builder: EmbedBuilderView, edit_index: int | None = None) -> None:
    sep_view = _SeparatorView(builder, edit_index=edit_index)
    await interaction.response.send_message(
        content="### Configurar Separador\nEscolha o tipo e o espacamento.", view=sep_view, ephemeral=True
    )


class _BtnEditarEmbed(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Editar Embed", style=discord.ButtonStyle.primary, row=1)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        guild = interaction.guild
        builder = EmbedBuilderView(self._bot, self._owner_id, self._module_slug, guild)
        await interaction.response.defer(ephemeral=True)
        await _open_builder(interaction, builder)


# ===========================================================================
# Fluxo de conversao (canal temporario + ffmpeg)
# ===========================================================================

def _hoje() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _pode_usar_sem_limite(bot, guild: discord.Guild, member: discord.Member) -> bool:
    if member.guild_permissions.administrator:
        return True
    cfg = _cfg(bot, guild.id)
    role_id = cfg.get("cargo_sem_limite_id")
    if not role_id:
        return False
    return any(r.id == role_id for r in member.roles)


def _usos_hoje(cfg: dict, user_id: int) -> int:
    return cfg.get("usos", {}).get(f"{user_id}:{_hoje()}", 0)


async def _registar_uso(bot, guild_id: int, user_id: int) -> None:
    cfg = _cfg(bot, guild_id)
    chave = f"{user_id}:{_hoje()}"
    cfg.setdefault("usos", {})[chave] = cfg.get("usos", {}).get(chave, 0) + 1
    await _save(bot, guild_id)


def _tutorial_embed(tool_key: str, guild: discord.Guild, member: discord.Member) -> discord.Embed:
    tool = _TOOLS[tool_key]
    passos = "\n".join(f"{i + 1}. {p}" for i, p in enumerate(tool["passos"]))
    embed = discord.Embed(
        title=tool["titulo_tutorial"],
        description=(
            "Para garantir uma conversao bem-sucedida, siga os passos abaixo:\n\n"
            f"**Como funciona o conversor?**\n{passos}\n\n"
            "\u2139\ufe0f Este canal sera excluido em 5 minutos!"
        ),
        color=_COR_PAINEL,
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else discord.Embed.Empty)
    return embed


class _TutorialView(discord.ui.View):
    def __init__(self, bot, tool_key: str, user_id: int):
        super().__init__(timeout=_TEMPO_AUTO_DELETE)
        self.bot = bot
        self.tool_key = tool_key
        self.user_id = user_id

    @discord.ui.button(label="Iniciar", style=discord.ButtonStyle.success)
    async def iniciar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(embed=_info_embed("Este canal nao e teu."), ephemeral=True)
            return
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)
        cog: ConversorCog = self.bot.get_cog("ConversorCog")
        if cog:
            await cog.processar_upload(interaction.channel, self.tool_key, interaction.user)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.danger)
    async def cancelar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(embed=_info_embed("Este canal nao e teu."), ephemeral=True)
            return
        await interaction.response.send_message(embed=_info_embed("Cancelado. O canal sera removido."), ephemeral=True)
        await asyncio.sleep(3)
        try:
            await interaction.channel.delete(reason="Conversor cancelado")
        except discord.HTTPException:
            pass


# ffmpeg vem empacotado junto do modulo em ffmpeg/bin/ffmpeg.exe (Windows).
# Se por algum motivo nao existir nesse caminho, cai para o "ffmpeg" do PATH.
_FFMPEG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ffmpeg", "bin", "ffmpeg.exe")


def _resolver_ffmpeg() -> str | None:
    if os.path.isfile(_FFMPEG_PATH):
        return _FFMPEG_PATH
    return shutil.which("ffmpeg")


async def _ffmpeg_disponivel() -> bool:
    return _resolver_ffmpeg() is not None


async def _run_ffmpeg(args: list[str]) -> tuple[bool, str]:
    executavel = _resolver_ffmpeg()
    if executavel is None:
        return False, "ffmpeg nao encontrado (nem em ffmpeg/bin/ffmpeg.exe nem no PATH)."
    proc = await asyncio.create_subprocess_exec(
        executavel, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, stderr = await proc.communicate()
    return proc.returncode == 0, stderr.decode(errors="ignore")[-1500:]


def _comando_ffmpeg(tool_key: str, entrada: str, saida: str) -> list[str]:
    if tool_key == "video_gif":
        return ["-y", "-i", entrada, "-vf", "fps=10,scale=480:-1:flags=lanczos", saida]
    if tool_key == "audio":
        return ["-y", "-i", entrada, "-vn", "-acodec", "libmp3lame", "-q:a", "2", saida]
    if tool_key == "pb":
        return ["-y", "-i", entrada, "-vf", "format=gray", saida]
    if tool_key == "compressor":
        ext = os.path.splitext(entrada)[1].lower()
        if ext in (".mp3", ".wav"):
            return ["-y", "-i", entrada, "-b:a", "96k", saida]
        return ["-y", "-i", entrada, "-vf", "scale=trunc(iw*0.75/2)*2:trunc(ih*0.75/2)*2", "-r", "24", "-b:v", "800k", "-b:a", "128k", saida]
    raise ValueError(f"Ferramenta desconhecida: {tool_key}")


def _saida_para(tool_key: str, entrada: str) -> str:
    pasta = os.path.dirname(entrada)
    base = str(uuid.uuid4())
    if tool_key == "video_gif":
        return os.path.join(pasta, f"{base}.gif")
    if tool_key == "audio":
        return os.path.join(pasta, f"{base}.mp3")
    if tool_key == "pb":
        ext = os.path.splitext(entrada)[1] or ".png"
        return os.path.join(pasta, f"{base}{ext}")
    if tool_key == "compressor":
        ext = os.path.splitext(entrada)[1] or ".mp4"
        return os.path.join(pasta, f"{base}{ext}")
    raise ValueError(f"Ferramenta desconhecida: {tool_key}")


# ===========================================================================
# Cog — botoes "Converter", canal temporario, processamento ffmpeg
# ===========================================================================

class ConversorCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._auto_delete_tasks: dict[int, asyncio.Task] = {}

    def _agendar_auto_delete(self, channel: discord.TextChannel, segundos: int) -> None:
        antigo = self._auto_delete_tasks.pop(channel.id, None)
        if antigo:
            antigo.cancel()

        async def _tarefa():
            try:
                await asyncio.sleep(segundos)
                await channel.delete(reason="Conversor - tempo esgotado")
            except (asyncio.CancelledError, discord.HTTPException):
                pass
            finally:
                self._auto_delete_tasks.pop(channel.id, None)

        self._auto_delete_tasks[channel.id] = self.bot.loop.create_task(_tarefa())

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = interaction.data.get("custom_id", "") if interaction.data else ""
        if custom_id != "conv_tool_select":
            return

        values = interaction.data.get("values", []) if interaction.data else []
        if not values:
            return
        tool_key = values[0]
        if tool_key not in _TOOLS:
            return

        guild = interaction.guild
        member = interaction.user
        cfg = _cfg(self.bot, guild.id)

        if not _pode_usar_sem_limite(self.bot, guild, member):
            usados = _usos_hoje(cfg, member.id)
            if usados >= _LIMITE_DIARIO_PADRAO:
                await interaction.response.send_message(
                    embed=_info_embed(
                        f"Ja atingiste o limite diario de **{_LIMITE_DIARIO_PADRAO}** conversoes. "
                        f"Tenta novamente amanha."
                    ),
                    ephemeral=True,
                )
                return

        if not await _ffmpeg_disponivel():
            await interaction.response.send_message(
                embed=_info_embed("O ffmpeg nao esta instalado no servidor do bot. Contacta um administrador."),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        canal_base = guild.get_channel(cfg.get("canal_embed_id")) if cfg.get("canal_embed_id") else interaction.channel
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, attach_files=True),
        }
        try:
            channel = await guild.create_text_channel(
                name=f"conversor-{member.name}"[:90],
                category=getattr(canal_base, "category", None),
                overwrites=overwrites,
                reason=f"Conversor - {tool_key} - {member}",
            )
        except discord.HTTPException:
            await interaction.followup.send(embed=_info_embed("Nao foi possivel criar o canal temporario."), ephemeral=True)
            return

        await channel.send(
            content=member.mention,
            embed=_tutorial_embed(tool_key, guild, member),
            view=_TutorialView(self.bot, tool_key, member.id),
        )
        self._agendar_auto_delete(channel, _TEMPO_AUTO_DELETE)

        await interaction.followup.send(embed=_info_embed(f"Canal criado: {channel.mention}"), ephemeral=True)

    async def processar_upload(self, channel: discord.TextChannel, tool_key: str, user: discord.abc.User) -> None:
        tool = _TOOLS[tool_key]
        await channel.send(
            embed=_info_embed(
                f"{user.mention}, envia agora o ficheiro (formatos aceites: "
                f"{', '.join(tool['formatos'])} - max {_TAMANHO_MAX_MB}MB). Tens 2 minutos."
            )
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == user.id and m.channel.id == channel.id and len(m.attachments) > 0

        try:
            msg = await self.bot.wait_for("message", check=check, timeout=120)
        except TimeoutError:
            await channel.send(embed=_info_embed("Tempo esgotado. O canal sera removido em breve."))
            self._agendar_auto_delete(channel, 10)
            return

        anexo = msg.attachments[0]
        ext = os.path.splitext(anexo.filename)[1].lower()
        if ext not in tool["formatos"]:
            await channel.send(embed=_info_embed(f"Formato `{ext}` nao aceite para esta ferramenta."))
            self._agendar_auto_delete(channel, 10)
            return
        if anexo.size > _TAMANHO_MAX_MB * 1024 * 1024:
            await channel.send(embed=_info_embed(f"O ficheiro excede o limite de {_TAMANHO_MAX_MB}MB."))
            self._agendar_auto_delete(channel, 10)
            return

        await channel.send(embed=_info_embed("A processar... isto pode demorar alguns segundos."))

        with tempfile.TemporaryDirectory() as tmp:
            entrada = os.path.join(tmp, f"{uuid.uuid4()}{ext}")
            await anexo.save(entrada)
            saida = _saida_para(tool_key, entrada)

            ok, erro = await _run_ffmpeg(_comando_ffmpeg(tool_key, entrada, saida))
            if not ok or not os.path.exists(saida):
                await channel.send(embed=_info_embed(f"Falha ao processar o ficheiro.\n```{erro[-500:]}```"))
                self._agendar_auto_delete(channel, 15)
                return

            guild = channel.guild
            if isinstance(user, discord.Member):
                await _registar_uso(self.bot, guild.id, user.id)

            try:
                await channel.send(
                    content=f"{user.mention}, aqui esta o resultado!",
                    file=discord.File(saida),
                )
            except discord.HTTPException:
                await channel.send(embed=_info_embed("O resultado ficou grande demais para enviar aqui."))

        await channel.send(embed=_info_embed(f"Este canal sera removido em {_TEMPO_APOS_USO} segundos."))
        self._agendar_auto_delete(channel, _TEMPO_APOS_USO)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ConversorCog(bot))