from __future__ import annotations

import asyncio
import copy
import random
import re
from datetime import datetime, timezone

import discord
from discord.http import Route

# ---------------------------------------------------------------------------
# Config: agora ligado ao MESMO sistema real usado no resto do bot
# (bot.get_guild_config / bot.save_guild_config), o mesmo padrao ja usado em
# config_vip.py, points.py e economy.py. Isto substitui o placeholder
# anterior (que guardava tudo num dict solto em bot._guild_configs e nunca
# persistia de verdade).
# ---------------------------------------------------------------------------
try:
    from bot.utils.panels import SectionConfigView, build_section_panel  # type: ignore
except Exception:  # pragma: no cover - fallback para permitir leitura isolada
    SectionConfigView = discord.ui.View  # type: ignore
    build_section_panel = None  # type: ignore


def _cfg(bot, guild_id: int) -> dict:
    """Retorna (e garante) a secao de configuracao da Telecena para o guild,
    usando o sistema de configuracao real do bot."""
    full_config = bot.get_guild_config(guild_id)
    return full_config.setdefault(SECTION, copy.deepcopy(DEFAULTS))


async def _save(bot, guild_id: int) -> None:
    """Salva a config do guild. Mesmo padrao de compatibilidade usado em
    config_vip.py / points.py / economy.py, para funcionar com diferentes
    assinaturas de bot.save_guild_config."""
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


def _has_perm(interaction: discord.Interaction) -> bool:
    perms = getattr(interaction.user, "guild_permissions", None)
    owner_id = interaction.guild.owner_id if interaction.guild else None
    return bool(perms and perms.manage_guild) or interaction.user.id == owner_id


def _ephemeral_embed(description: str, color: discord.Color = discord.Color.blurple()) -> discord.Embed:
    """Toda a mensagem que so o utilizador ve (avisos, escolhas, confirmacoes) usa isto."""
    return discord.Embed(description=description, color=color)


# ---------------------------------------------------------------------------
# Helpers de dinheiro — identicos aos usados em config_vip.py, para que o
# premio em saldo da Telecena use exatamente a mesma unidade (centavos) que
# a Loja de VIP e o sistema de saldo (bot.economy).
# ---------------------------------------------------------------------------

_MONEY_RE = re.compile(r"^\d+([.,]\d{1,2})?$")


def _parse_money(raw: str) -> int | None:
    """Converte '10,00', '100,50' ou '0.5' em centavos (int). None se invalido."""
    raw = raw.strip().replace("R$", "").strip()
    raw = raw.replace(" ", "")
    if not raw or not _MONEY_RE.match(raw):
        return None
    raw = raw.replace(",", ".")
    try:
        valor = float(raw)
    except ValueError:
        return None
    cents = round(valor * 100)
    if cents <= 0:
        return None
    return int(cents)


def _fmt_money(cents: int) -> str:
    return f"R$ {max(cents, 0) / 100:.2f}"


# ---------------------------------------------------------------------------
# Helpers de tempo — permitem escrever intervalos/duracoes no formato
# "5s", "5m", "5h", "5d" ou combinados tipo "1h30m", em vez de exigir que o
# utilizador saiba a quantidade exata de segundos.
# ---------------------------------------------------------------------------

_DURATION_RE = re.compile(r"(\d+)\s*([smhd])", re.IGNORECASE)


def _parse_duration(raw: str) -> int | None:
    """Converte '5m', '30s', '1h30m', '2d' etc em segundos totais. None se invalido."""
    if not raw:
        return None
    raw = raw.strip().lower().replace(" ", "")
    if not raw:
        return None
    matches = _DURATION_RE.findall(raw)
    if not matches:
        return None
    # garante que o texto e composto apenas pelos pares numero+unidade encontrados
    reconstructed = "".join(f"{n}{u}" for n, u in matches)
    if reconstructed != raw:
        return None
    unit_seconds = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    total = 0
    for n, u in matches:
        total += int(n) * unit_seconds[u]
    return total if total > 0 else None


def _fmt_duration(seconds: int | None) -> str:
    """Formata segundos de volta para algo legivel, ex: 5400 -> '1h30m'."""
    if not seconds:
        return "Nao definido."
    units = [("d", 86400), ("h", 3600), ("m", 60), ("s", 1)]
    parts = []
    remaining = int(seconds)
    for suffix, size in units:
        if remaining >= size:
            qty, remaining = divmod(remaining, size)
            parts.append(f"{qty}{suffix}")
    return "".join(parts) if parts else "0s"


# ===========================================================================
# Metadados do modulo
# ===========================================================================

MENU_INFO = {"name": "Telecena", "emoji": "", "description": "sorteio automatico"}
SECTION = "telecena"
TITLE = "Telecena"
DESCRIPTION = "Sorteio automatico e periodico integrado a economia da loja."

DEFAULTS = {
    "enabled": False,
    "channel_id": None,
    "interval_seconds": None,      # tempo entre sorteios
    "join_window_seconds": 30,     # janela de participacao
    "keyword": "participar",
    "prize_type": None,            # "role" | "balance"
    "prize_role_id": None,
    "prize_amount": None,          # premio em saldo, guardado em CENTAVOS (int)
    "ann_blocks": [],              # blocos do embed de anuncio (Components V2)
    "ann_color": 0x2ECC71,
}

_BLOCK_TYPE_LABELS = {
    "section": "Texto / Secao",
    "gallery": "Galeria",
    "separator": "Separador",
}

_EMPTY_PREVIEW_DESC = (
    "Nenhum bloco adicionado ainda.\n"
    "Usa Adicionar Item para comecar a montar o embed de anuncio."
)

# guarda os loops de sorteio ativos por guild
_active_loops: dict[int, asyncio.Task] = {}
_pending_entries: dict[int, set[int]] = {}
_collecting: dict[int, bool] = {}
# impede que um envio manual do embed e um envio automatico por intervalo
# abram dois sorteios ao mesmo tempo no mesmo guild
_round_active: dict[int, bool] = {}

# referencia unica da view persistente, usada para reatribuir o "dono" do
# component apos reconstrucoes (evita o warning "unknown view for item ...")
_panel_registry: dict[int, "TelecenaPanelView"] = {}


# ===========================================================================
# HTTP helpers (Components V2 cru)
# ===========================================================================

async def _http_post_followup(interaction: discord.Interaction, payload: dict) -> dict | None:
    route = Route(
        "POST", "/webhooks/{app_id}/{interaction_token}",
        app_id=interaction.application_id, interaction_token=interaction.token,
    )
    try:
        return await interaction.client.http.request(route, json=payload, params={"wait": "true"})
    except discord.HTTPException:
        return None


async def _http_patch_followup(interaction: discord.Interaction, message_id: int, payload: dict) -> dict | None:
    route = Route(
        "PATCH", "/webhooks/{app_id}/{interaction_token}/messages/{message_id}",
        app_id=interaction.application_id, interaction_token=interaction.token, message_id=message_id,
    )
    try:
        return await interaction.client.http.request(route, json=payload)
    except discord.HTTPException:
        return None


async def _http_post_channel_message(bot: discord.Client, channel_id: int, payload: dict) -> dict | None:
    route = Route("POST", "/channels/{channel_id}/messages", channel_id=channel_id)
    try:
        return await bot.http.request(route, json=payload)
    except discord.HTTPException:
        return None


# ===========================================================================
# Construcao dos componentes V2 a partir dos blocos guardados
# ===========================================================================

def _build_v2_components(cfg: dict) -> list:
    components: list = []
    for block in cfg.get("ann_blocks", []):
        btype = block.get("type")

        if btype == "section":
            text = block.get("text", "") or "-"
            has_btn = bool(block.get("button_label") and block.get("button_url"))
            has_img = bool(block.get("image_url", "").strip())

            if has_btn:
                components.append({
                    "type": 9,
                    "components": [{"type": 10, "content": text}],
                    "accessory": {
                        "type": 2, "style": 5,
                        "label": block["button_label"],
                        "url": block["button_url"],
                    },
                })
            elif has_img:
                components.append({
                    "type": 9,
                    "components": [{"type": 10, "content": text}],
                    "accessory": {"type": 11, "media": {"url": block["image_url"]}},
                })
            else:
                components.append({"type": 10, "content": text})

        elif btype == "gallery":
            items = [{"media": {"url": u}} for u in block.get("images", [])]
            if items:
                components.append({"type": 12, "items": items})

        elif btype == "separator":
            components.append({
                "type": 14,
                "divider": bool(block.get("has_line", False)),
                "spacing": int(block.get("spacing", 1)),
            })

    return components


def _builder_payload(cfg: dict, builder_view: "AnnBuilderView") -> dict:
    preview_inner = _build_v2_components(cfg)
    color = cfg.get("ann_color")

    if preview_inner:
        container: dict = {"type": 17, "components": preview_inner}
    else:
        container = {
            "type": 17,
            "components": [
                {"type": 10, "content": "## Preview do Anuncio da Telecena (V2)"},
                {"type": 14, "divider": False, "spacing": 1},
                {"type": 10, "content": _EMPTY_PREVIEW_DESC},
            ],
        }

    if color is not None:
        container["accent_color"] = color

    outer: list = [container, {"type": 14, "divider": True, "spacing": 1}]
    outer.extend(builder_view.to_components())

    return {
        "components": outer,
        "flags": 1 << 15,
        "embeds": [],
        "attachments": [],
        "content": "",
    }


def render_announcement_payload(cfg: dict) -> dict:
    """Payload final (sem controlos de builder) usado quando o sorteio abre de verdade."""
    inner = _build_v2_components(cfg)
    if not inner:
        inner = [{"type": 10, "content": "**Sorteio Telecena!**"}]

    container: dict = {"type": 17, "components": inner}
    color = cfg.get("ann_color")
    if color is not None:
        container["accent_color"] = color

    return {
        "components": [container],
        "flags": 1 << 15,
        "embeds": [],
        "attachments": [],
        "content": "",
    }


async def _open_ann_builder(interaction: discord.Interaction, builder: "AnnBuilderView") -> None:
    payload = _builder_payload(builder.cfg, builder)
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
            embed=_ephemeral_embed("Nao foi possivel abrir o builder. Verifique a ligacao e tente novamente."),
            ephemeral=True,
        )


async def _patch_ann_builder(interaction: discord.Interaction, builder: "AnnBuilderView") -> None:
    builder.rebuild()
    payload = _builder_payload(builder.cfg, builder)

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


# ===========================================================================
# SeparatorView
# ===========================================================================

class SepTipoSelect(discord.ui.Select):
    def __init__(self, sep_view: "SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(label="Com linha", value="com_linha",
                                  description="Adiciona uma linha divisoria visivel",
                                  default=sep_view._has_line is True),
            discord.SelectOption(label="Sem linha", value="sem_linha",
                                  description="Apenas espacamento, sem linha visivel",
                                  default=sep_view._has_line is False),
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


class SepEspacoSelect(discord.ui.Select):
    def __init__(self, sep_view: "SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(label="Pequeno", value="1",
                                  description="Espacamento reduzido entre blocos",
                                  default=sep_view._spacing == 1),
            discord.SelectOption(label="Grande", value="2",
                                  description="Espacamento amplo entre blocos",
                                  default=sep_view._spacing == 2),
        ]
        super().__init__(placeholder="Escolha o tamanho do espacamento", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._spacing = int(self.values[0])
        await self._sv._refresh(interaction)


class SepConfirmButton(discord.ui.Button):
    def __init__(self, sep_view: "SeparatorView"):
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if self._sv._has_line is None:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    embed=_ephemeral_embed("Escolhe o Tipo antes de confirmar."), ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        block = {"type": "separator", "has_line": self._sv._has_line, "spacing": self._sv._spacing}
        blocks = self._sv.builder.cfg.setdefault("ann_blocks", [])
        idx = self._sv.edit_index
        if idx is not None and 0 <= idx < len(blocks):
            blocks[idx] = block
        else:
            blocks.append(block)

        try:
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

        await _patch_ann_builder(interaction, self._sv.builder)


class SepCancelButton(discord.ui.Button):
    def __init__(self, sep_view: "SeparatorView"):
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


class SeparatorView(discord.ui.View):
    def __init__(self, builder: "AnnBuilderView", *, edit_index: int | None = None):
        super().__init__(timeout=120)
        self.builder = builder
        self.edit_index = edit_index
        self._sep_msg_id: int | None = None

        if edit_index is not None:
            block = builder.cfg["ann_blocks"][edit_index]
            self._has_line = block.get("has_line", False)
            self._spacing = block.get("spacing", 1)
        else:
            self._has_line = None
            self._spacing = 1

        self._build_items()

    def _build_items(self) -> None:
        self.clear_items()
        self.add_item(SepTipoSelect(self))
        self.add_item(SepEspacoSelect(self))
        self.add_item(SepConfirmButton(self))
        self.add_item(SepCancelButton(self))

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._build_items()
        embed = discord.Embed(
            title="Configurar Separador",
            description="Escolhe o tipo e o espacamento do separador.",
            color=discord.Color.blurple(),
        )
        try:
            await asyncio.wait_for(
                interaction.edit_original_response(content=None, embed=embed, view=self),
                timeout=5.0,
            )
            if self._sep_msg_id:
                interaction.client._connection.store_view(self, self._sep_msg_id)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


async def _open_separator_view(interaction: discord.Interaction, builder: "AnnBuilderView",
                                edit_index: int | None = None) -> None:
    sep_view = SeparatorView(builder, edit_index=edit_index)

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    embed = discord.Embed(
        title="Configurar Separador",
        description="Escolhe o tipo e o espacamento do separador.",
        color=discord.Color.blurple(),
    )
    try:
        msg = await asyncio.wait_for(
            interaction.followup.send(embed=embed, view=sep_view, ephemeral=True, wait=True),
            timeout=6.0,
        )
        sep_view._sep_msg_id = msg.id
        interaction.client._connection.store_view(sep_view, msg.id)
    except (asyncio.TimeoutError, discord.HTTPException) as e:
        try:
            await interaction.followup.send(
                embed=_ephemeral_embed(f"Nao foi possivel abrir o configurador do separador. ({e})"),
                ephemeral=True,
            )
        except Exception:
            pass


# ===========================================================================
# Modais do builder V2 (section, gallery, color)
# ===========================================================================

class SectionModal(discord.ui.Modal, title="Adicionar Texto / Secao"):
    image_url = discord.ui.TextInput(label="URL da imagem (opcional)", style=discord.TextStyle.short,
                                      required=False, max_length=512, placeholder="https://exemplo.com/banner.png")
    text = discord.ui.TextInput(label="Texto (suporta markdown do Discord)", style=discord.TextStyle.paragraph,
                                 required=True, max_length=2000,
                                 placeholder="Use {prize}, {channel}, {seconds}")
    button_label = discord.ui.TextInput(label="Texto do botao (opcional)", style=discord.TextStyle.short,
                                         required=False, max_length=80, placeholder="Ex: Ver Regras")
    button_url = discord.ui.TextInput(label="URL do botao (opcional)", style=discord.TextStyle.short,
                                       required=False, max_length=512, placeholder="https://exemplo.com")

    def __init__(self, builder: "AnnBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.cfg["ann_blocks"][edit_index]
            self.image_url.default = b.get("image_url", "")
            self.text.default = b.get("text", "")
            self.button_label.default = b.get("button_label", "")
            self.button_url.default = b.get("button_url", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        block = {
            "type": "section",
            "image_url": self.image_url.value.strip(),
            "text": self.text.value,
            "button_label": self.button_label.value.strip(),
            "button_url": self.button_url.value.strip(),
        }
        blocks = self.builder.cfg.setdefault("ann_blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_ann_builder(interaction, self.builder)


class GalleryModal(discord.ui.Modal, title="Galeria de Imagens"):
    links = discord.ui.TextInput(label="Links de imagens (um por linha)", style=discord.TextStyle.paragraph,
                                  required=True, max_length=4000,
                                  placeholder="https://exemplo.com/imagem1.png\nhttps://exemplo.com/imagem2.png")

    def __init__(self, builder: "AnnBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.cfg["ann_blocks"][edit_index]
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
                    embed=_ephemeral_embed("Nenhum link valido fornecido."), ephemeral=True)
            except Exception:
                pass
            return
        block = {"type": "gallery", "images": urls}
        blocks = self.builder.cfg.setdefault("ann_blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_ann_builder(interaction, self.builder)


class ColorModal(discord.ui.Modal, title="Definir Cor da Borda"):
    hex_color = discord.ui.TextInput(label="Cor em hexadecimal (sem #)", placeholder="Ex: 2ECC71",
                                      max_length=7, required=True)

    def __init__(self, builder: "AnnBuilderView"):
        super().__init__()
        self.builder = builder
        self.hex_color.default = hex(builder.cfg.get("ann_color", 0x2ECC71))[2:].upper()

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        raw = self.hex_color.value.strip().lstrip("#")
        try:
            color = int(raw, 16)
        except ValueError:
            try:
                await interaction.followup.send(
                    embed=_ephemeral_embed("Cor invalida. Usa formato hexadecimal sem #, ex: 2ECC71."),
                    ephemeral=True,
                )
            except Exception:
                pass
            return
        self.builder.cfg["ann_color"] = color
        await _patch_ann_builder(interaction, self.builder)


# ===========================================================================
# AnnBuilderView — builder do embed de anuncio (Components V2)
# ===========================================================================

class AnnBuilderView(discord.ui.View):
    def __init__(self, panel_view: "TelecenaPanelView", cfg: dict):
        super().__init__(timeout=600)
        self.panel_view = panel_view
        self.cfg: dict = cfg
        self.message_id: int | None = None
        self._add_items()

    def _add_items(self) -> None:
        self.add_item(AddItemSelect(self))
        self.add_item(EditItemSelect(self))
        self.add_item(ColorButton(self))
        self.add_item(SaveEmbedButton(self))
        self.add_item(SendEmbedButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()

    def _check(self, i: discord.Interaction) -> bool:
        return _has_perm(i)


class AddItemSelect(discord.ui.Select):
    def __init__(self, builder: AnnBuilderView):
        options = [
            discord.SelectOption(label="Texto / Secao", value="section",
                                  description="Texto com botao de link opcional"),
            discord.SelectOption(label="Galeria", value="gallery",
                                  description="Imagens do anuncio"),
            discord.SelectOption(label="Separador", value="separator",
                                  description="Linha ou espaco entre blocos"),
            discord.SelectOption(label="Resetar Tudo", value="reset",
                                  description="Remove todos os blocos configurados"),
        ]
        super().__init__(placeholder="Adicionar item", options=options, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message(embed=_ephemeral_embed("Sem permissao."), ephemeral=True)
            return

        btype = self.values[0]

        if btype == "reset":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            self.builder.cfg["ann_blocks"] = []
            await _patch_ann_builder(interaction, self.builder)

        elif btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.send_modal(SectionModal(self.builder)), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass

        elif btype == "separator":
            await _open_separator_view(interaction, self.builder)

        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.send_modal(GalleryModal(self.builder)), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class EditItemSelect(discord.ui.Select):
    def __init__(self, builder: AnnBuilderView):
        blocks = builder.cfg.get("ann_blocks", [])
        options = []

        for i, block in enumerate(blocks):
            btype = block.get("type", "")
            label = _BLOCK_TYPE_LABELS.get(btype, btype)

            if btype == "section":
                has_img = "img " if block.get("image_url", "").strip() else ""
                txt = (block.get("text", "") or "-")[:35]
                preview = f"{has_img}{txt}".strip()
            elif btype == "gallery":
                preview = f"{len(block.get('images', []))} imagem(ns)"
            elif btype == "separator":
                preview = "com linha" if block.get("has_line") else "sem linha"
            else:
                preview = ""

            options.append(discord.SelectOption(
                label=f"[{i + 1}] {label}", value=str(i),
                description=(preview[:50] if preview else "Clica para editar"),
            ))

        disabled = not options
        if disabled:
            options = [discord.SelectOption(label="Nenhum item adicionado", value="_none")]

        super().__init__(placeholder="Editar item", options=options, disabled=disabled, row=1)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message(embed=_ephemeral_embed("Sem permissao."), ephemeral=True)
            return

        if self.values[0] == "_none":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            return

        idx = int(self.values[0])
        block = self.builder.cfg["ann_blocks"][idx]
        btype = block.get("type")

        if btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(SectionModal(self.builder, edit_index=idx)), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        elif btype == "separator":
            await _open_separator_view(interaction, self.builder, edit_index=idx)
        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(GalleryModal(self.builder, edit_index=idx)), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        else:
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class ColorButton(discord.ui.Button):
    def __init__(self, builder: AnnBuilderView):
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message(embed=_ephemeral_embed("Sem permissao."), ephemeral=True)
            return
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.send_modal(ColorModal(self.builder)), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass


class SaveEmbedButton(discord.ui.Button):
    def __init__(self, builder: AnnBuilderView):
        super().__init__(label="Salvar", style=discord.ButtonStyle.success, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message(embed=_ephemeral_embed("Sem permissao."), ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        blocks = self.builder.cfg.get("ann_blocks", [])
        if not blocks:
            msg_payload = {
                "components": [{"type": 10, "content": "Adiciona pelo menos um bloco antes de salvar."}],
                "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
            }
            if self.builder.message_id:
                await _http_patch_followup(interaction, self.builder.message_id, msg_payload)
            return

        bot = self.builder.panel_view.bot
        cfg = _cfg(bot, interaction.guild_id)
        cfg["ann_blocks"] = copy.deepcopy(blocks)
        cfg["ann_color"] = self.builder.cfg.get("ann_color", 0x2ECC71)
        await _save(bot, interaction.guild_id)

        confirm_payload = {
            "components": [{"type": 10, "content": "Embed de anuncio da Telecena guardado com sucesso.\nPodes fechar esta janela."}],
            "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
        }
        if self.builder.message_id:
            await _http_patch_followup(interaction, self.builder.message_id, confirm_payload)


class SendEmbedButton(discord.ui.Button):
    """
    Envia o embed de anuncio (Components V2) no canal de telecena — e esse
    envio E o gatilho do sorteio, exatamente como um envio automatico por
    intervalo. Ao clicar aqui: o embed atual do builder e guardado como o
    embed oficial da Telecena, e uma rodada de sorteio comeca de imediato
    (abre a participacao pela palavra-chave, espera a duracao configurada
    e sorteia um vencedor).
    """

    def __init__(self, builder: AnnBuilderView):
        super().__init__(label="Enviar", style=discord.ButtonStyle.success, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message(embed=_ephemeral_embed("Sem permissao."), ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        blocks = self.builder.cfg.get("ann_blocks", [])
        if not blocks:
            msg_payload = {
                "components": [{"type": 10, "content": "Adiciona pelo menos um bloco antes de enviar."}],
                "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
            }
            if self.builder.message_id:
                await _http_patch_followup(interaction, self.builder.message_id, msg_payload)
            return

        bot = self.builder.panel_view.bot
        guild_id = interaction.guild_id
        cfg = _cfg(bot, guild_id)
        channel_id = cfg.get("channel_id")
        channel = bot.get_channel(channel_id) if channel_id else None

        if channel is None:
            fail_payload = {
                "components": [{
                    "type": 10,
                    "content": (
                        "Nenhum canal de telecena definido. Usa **Definir Canal** no painel "
                        "principal antes de enviar."
                    ),
                }],
                "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
            }
            if self.builder.message_id:
                await _http_patch_followup(interaction, self.builder.message_id, fail_payload)
            return

        if _round_active.get(guild_id):
            busy_payload = {
                "components": [{
                    "type": 10,
                    "content": (
                        "Ja existe um sorteio a decorrer neste servidor neste momento. "
                        "Espera ele terminar antes de enviar outro embed."
                    ),
                }],
                "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
            }
            if self.builder.message_id:
                await _http_patch_followup(interaction, self.builder.message_id, busy_payload)
            return

        # guarda este embed como o embed oficial da Telecena (mesmo que o
        # utilizador ainda nao tenha clicado em "Salvar"), para que o envio
        # manual e os envios automaticos por intervalo usem sempre o mesmo
        # anuncio configurado aqui.
        cfg["ann_blocks"] = copy.deepcopy(blocks)
        cfg["ann_color"] = self.builder.cfg.get("ann_color", 0x2ECC71)
        await _save(bot, guild_id)

        # o envio do embed E o gatilho do sorteio: dispara a rodada em
        # background (ela fica a espera dos participantes durante a
        # duracao configurada, por isso nao pode ser aguardada aqui).
        bot.loop.create_task(_run_raffle_round(bot, guild_id))

        confirm_payload = {
            "components": [{
                "type": 10,
                "content": f"Embed guardado e sorteio iniciado em <#{channel.id}>.",
            }],
            "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
        }
        if self.builder.message_id:
            await _http_patch_followup(interaction, self.builder.message_id, confirm_payload)


# ===========================================================================
# Painel principal (embed classico)
# ===========================================================================

def _status_str(cfg: dict) -> str:
    return "Ativado" if cfg.get("enabled") else "Desativado"


def _tempo_str(cfg: dict) -> str:
    return _fmt_duration(cfg.get("interval_seconds"))


def _duracao_str(cfg: dict) -> str:
    return _fmt_duration(cfg.get("join_window_seconds"))


def _palavra_str(cfg: dict) -> str:
    return f"`{cfg.get('keyword', 'participar')}`"


def _premio_str(cfg: dict) -> str:
    ptype = cfg.get("prize_type")
    if ptype == "role" and cfg.get("prize_role_id"):
        return f"<@&{cfg['prize_role_id']}>"
    if ptype == "balance" and cfg.get("prize_amount"):
        return f"{_fmt_money(cfg['prize_amount'])} de saldo"
    return "Nao definido."


def build_main_embed(guild: discord.Guild, cfg: dict) -> discord.Embed:
    color = discord.Color(cfg.get("ann_color", 0x2ECC71)) if cfg.get("enabled") else discord.Color.dark_grey()
    embed = discord.Embed(title=f"Telecena - {guild.name}", color=color, timestamp=datetime.now(timezone.utc))
    canal = f"<#{cfg['channel_id']}>" if cfg.get("channel_id") else "Nao definido."
    embed.add_field(
        name="Informacoes",
        value=(
            f"Status: {_status_str(cfg)}\n"
            f"Canal Envio: {canal}\n"
            f"Intervalo Envio: {_tempo_str(cfg)}\n"
            f"Duracao Participacao: {_duracao_str(cfg)}\n"
            f"Palavra: {_palavra_str(cfg)}\n"
            f"Premio: {_premio_str(cfg)}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Observacoes",
        value="Podes definir um cargo para a premiacao ou saldo para a loja de VIP/Cargos do bot.",
        inline=False,
    )
    return embed


class TelecenaPanelView(discord.ui.View):
    """
    View persistente (timeout=None) do painel principal.

    IMPORTANTE para evitar o warning "unknown view for item ...":
    sempre que esta view for (re)enviada ou editada, chama
    `register_panel(bot, message_id, view)` logo a seguir, para o
    discord.py conseguir voltar a associar os botoes a esta instancia.
    Isto ja e feito automaticamente dentro de `send_panel` e `refresh`
    abaixo — usa sempre essas duas funcoes, nunca envies a view a mao.
    """

    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot
        self.message_id: int | None = None
        self._add_items()

    def _add_items(self) -> None:
        self.add_item(ToggleButton(self))
        self.add_item(DefinirCanalButton(self))
        self.add_item(DefinirPremioButton(self))
        self.add_item(DefinirTempoButton(self))
        self.add_item(DefinirPalavraButton(self))
        self.add_item(ResetarButton(self))
        self.add_item(EmbedButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()

    def _check(self, i: discord.Interaction) -> bool:
        return _has_perm(i)

    def _register(self) -> None:
        if self.message_id:
            try:
                self.bot._connection.store_view(self, self.message_id)
            except Exception:
                pass

    async def refresh(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        cfg = _cfg(self.bot, guild.id)
        self.rebuild()
        embed = build_main_embed(guild, cfg)
        try:
            msg = await interaction.edit_original_response(embed=embed, view=self)
            if msg is not None:
                self.message_id = msg.id
        except discord.HTTPException:
            try:
                await interaction.response.edit_message(embed=embed, view=self)
                if interaction.message is not None:
                    self.message_id = interaction.message.id
            except discord.HTTPException:
                pass
        self._register()


async def send_panel(bot, target) -> "TelecenaPanelView":
    """
    Usa esta funcao para abrir o painel pela primeira vez, a partir de um
    comando/menu (target pode ser um discord.Interaction ou um
    discord.abc.Messageable). Garante que a view fica registada, evitando
    o warning "unknown view for item ...".
    """
    guild = target.guild
    cfg = _cfg(bot, guild.id)
    embed = build_main_embed(guild, cfg)
    view = TelecenaPanelView(bot)

    if isinstance(target, discord.Interaction):
        if not target.response.is_done():
            await target.response.send_message(embed=embed, view=view, ephemeral=True)
            msg = await target.original_response()
        else:
            msg = await target.followup.send(embed=embed, view=view, ephemeral=True, wait=True)
    else:
        msg = await target.send(embed=embed, view=view)

    view.message_id = msg.id
    view._register()
    _panel_registry[guild.id] = view
    return view


class ToggleButton(discord.ui.Button):
    def __init__(self, panel: TelecenaPanelView):
        super().__init__(label="Ativar / Desativar", style=discord.ButtonStyle.success, row=0)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.panel._check(interaction):
            await interaction.response.send_message(embed=_ephemeral_embed("Sem permissao."), ephemeral=True)
            return
        cfg = _cfg(self.panel.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        await _save(self.panel.bot, interaction.guild_id)

        if cfg["enabled"]:
            start_telecena_loop(self.panel.bot, interaction.guild_id)
        else:
            stop_telecena_loop(interaction.guild_id)

        try:
            await interaction.response.defer()
        except discord.HTTPException:
            pass
        await self.panel.refresh(interaction)


class DefinirCanalButton(discord.ui.Button):
    def __init__(self, panel: TelecenaPanelView):
        super().__init__(label="Definir Canal", style=discord.ButtonStyle.primary, row=0)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.panel._check(interaction):
            await interaction.response.send_message(embed=_ephemeral_embed("Sem permissao."), ephemeral=True)
            return
        view = ChannelPickerView(self.panel)
        embed = _ephemeral_embed("Escolhe o canal de envio do sorteio.")
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class ChannelPickerView(discord.ui.View):
    def __init__(self, panel: TelecenaPanelView):
        super().__init__(timeout=120)
        self.panel = panel
        self.add_item(ChannelPickerSelect(panel))


class ChannelPickerSelect(discord.ui.ChannelSelect):
    def __init__(self, panel: TelecenaPanelView):
        super().__init__(placeholder="Selecionar canal de texto", channel_types=[discord.ChannelType.text])
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.panel.bot, interaction.guild_id)
        cfg["channel_id"] = self.values[0].id
        await _save(self.panel.bot, interaction.guild_id)
        embed = _ephemeral_embed(f"Canal definido: <#{self.values[0].id}>", color=discord.Color.green())
        await interaction.response.edit_message(embed=embed, view=None)
        await self.panel.refresh(interaction)


class DefinirTempoButton(discord.ui.Button):
    def __init__(self, panel: TelecenaPanelView):
        super().__init__(label="Definir Tempo", style=discord.ButtonStyle.primary, row=0)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.panel._check(interaction):
            await interaction.response.send_message(embed=_ephemeral_embed("Sem permissao."), ephemeral=True)
            return
        cfg = _cfg(self.panel.bot, interaction.guild_id)
        await interaction.response.send_modal(TempoModal(self.panel, cfg))


class TempoModal(discord.ui.Modal, title="Definir Tempos da Telecena"):
    intervalo = discord.ui.TextInput(
        label="Intervalo entre sorteios",
        placeholder="Ex: 5m, 30s, 1h, 1h30m",
        max_length=20,
    )
    duracao = discord.ui.TextInput(
        label="Duracao da participacao",
        placeholder="Ex: 5m, 30s, 1h",
        max_length=20,
    )

    def __init__(self, panel: TelecenaPanelView, cfg: dict):
        super().__init__()
        self.panel = panel
        if cfg.get("interval_seconds"):
            self.intervalo.default = _fmt_duration(cfg["interval_seconds"])
        if cfg.get("join_window_seconds"):
            self.duracao.default = _fmt_duration(cfg["join_window_seconds"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        intervalo_secs = _parse_duration(self.intervalo.value)
        duracao_secs = _parse_duration(self.duracao.value)

        if intervalo_secs is None or duracao_secs is None:
            await interaction.response.send_message(
                embed=_ephemeral_embed(
                    "Tempo invalido. Usa numero + unidade (s = segundos, m = minutos, "
                    "h = horas, d = dias), ex: `5m`, `30s`, `1h30m`."
                ),
                ephemeral=True,
            )
            return

        cfg = _cfg(self.panel.bot, interaction.guild_id)
        cfg["interval_seconds"] = intervalo_secs
        cfg["join_window_seconds"] = duracao_secs
        await _save(self.panel.bot, interaction.guild_id)
        await interaction.response.defer()
        await self.panel.refresh(interaction)


class DefinirPalavraButton(discord.ui.Button):
    def __init__(self, panel: TelecenaPanelView):
        super().__init__(label="Definir Palavra", style=discord.ButtonStyle.primary, row=1)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.panel._check(interaction):
            await interaction.response.send_message(embed=_ephemeral_embed("Sem permissao."), ephemeral=True)
            return
        cfg = _cfg(self.panel.bot, interaction.guild_id)
        await interaction.response.send_modal(PalavraModal(self.panel, cfg))


class PalavraModal(discord.ui.Modal, title="Definir Palavra de Participacao"):
    palavra = discord.ui.TextInput(
        label="Palavra para participar",
        placeholder="Ex: sacar, participar, eu quero",
        max_length=50,
    )

    def __init__(self, panel: TelecenaPanelView, cfg: dict):
        super().__init__()
        self.panel = panel
        self.palavra.default = cfg.get("keyword", "participar")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        palavra = self.palavra.value.strip().lower()
        if not palavra:
            await interaction.response.send_message(
                embed=_ephemeral_embed("A palavra nao pode estar vazia."), ephemeral=True)
            return
        cfg = _cfg(self.panel.bot, interaction.guild_id)
        cfg["keyword"] = palavra
        await _save(self.panel.bot, interaction.guild_id)
        await interaction.response.defer()
        await self.panel.refresh(interaction)


class DefinirPremioButton(discord.ui.Button):
    def __init__(self, panel: TelecenaPanelView):
        super().__init__(label="Definir Premio", style=discord.ButtonStyle.primary, row=0)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.panel._check(interaction):
            await interaction.response.send_message(embed=_ephemeral_embed("Sem permissao."), ephemeral=True)
            return
        cfg = _cfg(self.panel.bot, interaction.guild_id)
        cargo = f"<@&{cfg['prize_role_id']}>" if cfg.get("prize_role_id") else "Nao definido."
        saldo = _fmt_money(cfg["prize_amount"]) if cfg.get("prize_amount") else "Nao definido."
        embed = discord.Embed(
            description=f"Cargo Premiado: {cargo}\nSaldo Premiado: {saldo}",
            color=discord.Color.blurple(),
        )
        view = PrizeMenuView(self.panel)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class PrizeMenuView(discord.ui.View):
    def __init__(self, panel: TelecenaPanelView):
        super().__init__(timeout=120)
        self.panel = panel
        self.add_item(DefinirCargoButton(panel))
        self.add_item(DefinirSaldoButton(panel))


class DefinirCargoButton(discord.ui.Button):
    def __init__(self, panel: TelecenaPanelView):
        super().__init__(label="Definir Cargo", style=discord.ButtonStyle.success, row=0)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        view = discord.ui.View(timeout=120)
        view.add_item(RolePickerSelect(self.panel))
        embed = _ephemeral_embed("Escolhe o cargo premiado.")
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class RolePickerSelect(discord.ui.RoleSelect):
    def __init__(self, panel: TelecenaPanelView):
        super().__init__(placeholder="Selecionar cargo")
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.panel.bot, interaction.guild_id)
        cfg["prize_type"] = "role"
        cfg["prize_role_id"] = self.values[0].id
        cfg["prize_amount"] = None
        await _save(self.panel.bot, interaction.guild_id)
        embed = _ephemeral_embed(f"Cargo premiado definido: {self.values[0].mention}", color=discord.Color.green())
        await interaction.response.edit_message(embed=embed, view=None)
        await self.panel.refresh(interaction)


class DefinirSaldoButton(discord.ui.Button):
    def __init__(self, panel: TelecenaPanelView):
        super().__init__(label="Definir Saldo", style=discord.ButtonStyle.success, row=0)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(SaldoModal(self.panel))


class SaldoModal(discord.ui.Modal, title="Definir Saldo Premiado"):
    valor = discord.ui.TextInput(
        label="Valor do saldo",
        placeholder="Ex: 10,00  |  100,50",
        max_length=12,
    )

    def __init__(self, panel: TelecenaPanelView):
        super().__init__()
        self.panel = panel

    async def on_submit(self, interaction: discord.Interaction) -> None:
        # Guardado em CENTAVOS (mesma unidade usada pela Loja de VIP e por
        # bot.economy), para que o premio da Telecena entre corretamente no
        # saldo do vencedor e seja lido sem erro de conversao na loja.
        cents = _parse_money(self.valor.value)
        if cents is None:
            await interaction.response.send_message(
                embed=_ephemeral_embed("Valor invalido. Utilize por exemplo: `10,00` ou `100,50`."),
                ephemeral=True,
            )
            return
        cfg = _cfg(self.panel.bot, interaction.guild_id)
        cfg["prize_type"] = "balance"
        cfg["prize_amount"] = cents
        cfg["prize_role_id"] = None
        await _save(self.panel.bot, interaction.guild_id)
        await interaction.response.defer()
        await self.panel.refresh(interaction)


class ResetarButton(discord.ui.Button):
    def __init__(self, panel: TelecenaPanelView):
        super().__init__(label="Resetar", style=discord.ButtonStyle.danger, row=1)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.panel._check(interaction):
            await interaction.response.send_message(embed=_ephemeral_embed("Sem permissao."), ephemeral=True)
            return
        stop_telecena_loop(interaction.guild_id)
        cfg = _cfg(self.panel.bot, interaction.guild_id)
        cfg.clear()
        cfg.update(copy.deepcopy(DEFAULTS))
        await _save(self.panel.bot, interaction.guild_id)
        await interaction.response.defer()
        await self.panel.refresh(interaction)


class EmbedButton(discord.ui.Button):
    """Abre o builder V2 para editar o embed de anuncio da Telecena."""

    def __init__(self, panel: TelecenaPanelView):
        super().__init__(label="Embed", style=discord.ButtonStyle.secondary, row=1)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.panel._check(interaction):
            await interaction.response.send_message(embed=_ephemeral_embed("Sem permissao."), ephemeral=True)
            return

        cfg = _cfg(self.panel.bot, interaction.guild_id)
        working_cfg = {
            "ann_blocks": copy.deepcopy(cfg.get("ann_blocks", [])),
            "ann_color": cfg.get("ann_color", 0x2ECC71),
        }
        builder = AnnBuilderView(self.panel, working_cfg)

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        await _open_ann_builder(interaction, builder)


# ===========================================================================
# Motor do sorteio
# ===========================================================================

async def _award_balance(bot, guild_id: int, user_id: int, amount_cents: int) -> bool:
    """Credita o premio (em centavos) no MESMO sistema de saldo usado pela
    Loja de VIP (bot.economy, criado em economy.py). Retorna True se o
    credito foi efetuado, False se bot.economy nao estiver disponivel."""
    economy = getattr(bot, "economy", None)
    if economy is not None and hasattr(economy, "add_balance"):
        try:
            await economy.add_balance(guild_id, user_id, amount_cents)
            return True
        except Exception:
            return False
    return False


async def _run_raffle_round(bot, guild_id: int) -> None:
    """
    Executa uma rodada completa da Telecena: envia o embed V2 configurado
    (o mesmo `render_announcement_payload` usado no builder), abre a janela
    de participacao, coleta quem escreveu a palavra-chave e sorteia um
    vencedor.

    Esta funcao E o gatilho do sorteio. Tanto o loop automatico
    (`_telecena_loop`, respeitando o intervalo definido) como o botao
    "Enviar" do builder do embed chamam exatamente esta funcao — assim o
    sorteio comeca sempre da mesma forma, nao importa quem mandou o embed.
    """
    if _round_active.get(guild_id):
        return
    _round_active[guild_id] = True
    try:
        cfg = _cfg(bot, guild_id)
        channel = bot.get_channel(cfg.get("channel_id"))
        if channel is None:
            return

        keyword = cfg.get("keyword", "participar").strip().lower()
        window = int(cfg.get("join_window_seconds", 30))

        payload = render_announcement_payload(cfg)
        await _http_post_channel_message(bot, channel.id, payload)

        entries: set[int] = set()
        _pending_entries[guild_id] = entries
        _collecting[guild_id] = True

        def check(message: discord.Message) -> bool:
            return (
                message.guild is not None
                and message.guild.id == guild_id
                and message.channel.id == channel.id
                and message.content.strip().lower() == keyword
                and not message.author.bot
            )

        async def _listener(message: discord.Message) -> None:
            if _collecting.get(guild_id) and check(message):
                entries.add(message.author.id)
                try:
                    await message.add_reaction("💰")
                except discord.HTTPException:
                    pass

        bot.add_listener(_listener, name="on_message")
        try:
            await asyncio.sleep(window)
        finally:
            _collecting[guild_id] = False
            try:
                bot.remove_listener(_listener, name="on_message")
            except Exception:
                pass

        if not entries:
            await channel.send(embed=discord.Embed(
                description="Sorteio encerrado, ninguem participou desta vez.",
                color=discord.Color.dark_grey(),
            ))
            return

        winner_id = random.choice(list(entries))
        guild = bot.get_guild(guild_id)
        member = guild.get_member(winner_id) if guild else None

        if cfg.get("prize_type") == "role" and cfg.get("prize_role_id") and member:
            role = guild.get_role(cfg["prize_role_id"])
            if role:
                try:
                    await member.add_roles(role, reason="Vencedor da Telecena")
                except discord.HTTPException:
                    pass
            premio_cargo = role.mention if role else "o cargo"
            await channel.send(
                embed=discord.Embed(
                    description=f"Parabéns <@{winner_id}> confira o seu novo cargo {premio_cargo} no perfil ",
                    color=discord.Color.green(),
                ),
            )
        elif cfg.get("prize_type") == "balance" and cfg.get("prize_amount"):
            credited = await _award_balance(bot, guild_id, winner_id, cfg["prize_amount"])
            if credited:
                await channel.send(
                    embed=discord.Embed(
                        description=(
                            f"Parabéns <@{winner_id}> você acabou de ganhar {_fmt_money(cfg['prize_amount'])}, "
                            "pode gastar na lojinha."
                        ),
                        color=discord.Color.green(),
                    ),
                )
            else:
                await channel.send(
                    content=f"<@{winner_id}>",
                    embed=discord.Embed(
                        description=(
                            f"<@{winner_id}> voce acabou de ganhar {_fmt_money(cfg['prize_amount'])}, "
                            "mas nao foi possivel creditar automaticamente. Contacte um administrador."
                        ),
                        color=discord.Color.orange(),
                    ),
                )
        else:
            await channel.send(
                content=f"<@{winner_id}>",
                embed=discord.Embed(
                    description=f"<@{winner_id}> voce acabou de ganhar o sorteio! (premio nao configurado)",
                    color=discord.Color.green(),
                ),
            )
    finally:
        _round_active[guild_id] = False


async def _telecena_loop(bot, guild_id: int) -> None:
    """
    Cada volta do loop: envia o embed (o envio E o gatilho que abre a
    participacao), fica a espera dos participantes durante
    `join_window_seconds` e sorteia um vencedor — tudo isto dentro de
    `_run_raffle_round`. Depois disso o loop so dorme o tempo que falta
    para completar o `interval_seconds` configurado, e repete.

    A primeira rodada acontece IMEDIATAMENTE quando a Telecena e ativada
    (nao espera um intervalo inteiro antes do primeiro embed), por isso
    o "Intervalo entre sorteios" passa a ser respeitado desde o inicio.
    """
    try:
        while True:
            cfg = _cfg(bot, guild_id)
            if not cfg.get("enabled"):
                return
            interval = cfg.get("interval_seconds")
            if not interval:
                return

            round_start = asyncio.get_event_loop().time()
            await _run_raffle_round(bot, guild_id)

            cfg = _cfg(bot, guild_id)
            if not cfg.get("enabled"):
                return
            interval = cfg.get("interval_seconds") or interval

            elapsed = asyncio.get_event_loop().time() - round_start
            remaining = interval - elapsed
            if remaining > 0:
                await asyncio.sleep(remaining)
    except asyncio.CancelledError:
        return


def start_telecena_loop(bot, guild_id: int) -> None:
    existing = _active_loops.get(guild_id)
    if existing and not existing.done():
        return
    task = bot.loop.create_task(_telecena_loop(bot, guild_id))
    _active_loops[guild_id] = task


def stop_telecena_loop(guild_id: int) -> None:
    task = _active_loops.pop(guild_id, None)
    if task and not task.done():
        task.cancel()


def resume_all_loops(bot) -> None:
    """Chama isto no on_ready do bot para retomar sorteios ativos apos
    reinicio. Agora le a config real (bot.get_guild_config) para cada guild
    em que o bot esta, em vez do dict placeholder antigo."""
    for guild in bot.guilds:
        section_cfg = _cfg(bot, guild.id)
        if section_cfg.get("enabled") and section_cfg.get("interval_seconds"):
            start_telecena_loop(bot, guild.id)


# ===========================================================================
# Integracao com o loader de modulos
# ===========================================================================

async def build_panel(guild: discord.Guild, bot, config):
    """
    Devolve (embed, view). Se o teu loader so espera o embed, chama
    `send_panel(bot, interaction)` em vez desta funcao para abrir o painel
    ja com os botoes corretamente registados.
    """
    cfg = _cfg(bot, guild.id)
    embed = build_main_embed(guild, cfg)
    view = TelecenaPanelView(bot)
    return embed, view


class ConfigView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug

    async def build(self, guild: discord.Guild) -> tuple[discord.Embed, TelecenaPanelView]:
        cfg = _cfg(self.bot, guild.id)
        embed = build_main_embed(guild, cfg)
        panel = TelecenaPanelView(self.bot)
        return embed, panel
