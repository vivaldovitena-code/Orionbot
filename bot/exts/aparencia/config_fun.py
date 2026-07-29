from __future__ import annotations

import asyncio
from typing import Any

import aiohttp
import discord

from bot.utils.panels import SectionConfigView, build_section_panel

# ── Metadados do módulo ────────────────────────────────────
MENU_INFO = {
    "name": "Aparencia",
    "description": "Prefixo, embeds, avatar e nickname",
}

SECTION     = "appearance"
TITLE       = "Aparencia"
DESCRIPTION = "Configure prefixo visual, cor dos embeds, avatar, banner e nickname."

DEFAULTS: dict[str, Any] = {
    "enabled":     True,
    "prefix":      None,
    "embed_color": None,
    "avatar_url":  None,
    "banner_url":  None,
    "nickname":    None,
}

# ── Banner fixo do painel (troca aqui pelo teu link) ──────
PANEL_BANNER_URL: str | None = "https://i.imgur.com/v5OMo10.webp"
# ──────────────────────────────────────────────────────────

# Timeout (segundos) para aguardar a resposta no chat
INPUT_TIMEOUT = 60


# ── Helpers ────────────────────────────────────────────────

def _get_section(config: Any) -> dict[str, Any]:
    raw = config.get(SECTION, {}) if config else {}
    return {**DEFAULTS, **raw}


def _color_from_hex(hex_str: str | None) -> int:
    if not hex_str:
        return 0xFFFFFF
    try:
        return int(hex_str.lstrip("#"), 16)
    except ValueError:
        return 0xFFFFFF


def _is_valid_hex(value: str) -> bool:
    cleaned = value.lstrip("#")
    if len(cleaned) not in (3, 6):
        return False
    try:
        int(cleaned, 16)
        return True
    except ValueError:
        return False


def _is_valid_url(value: str) -> bool:
    return value.startswith(("http://", "https://"))


# ── Fetch de imagem a partir de URL ───────────────────────

async def _fetch_image_bytes(url: str) -> bytes | None:
    """Descarrega a imagem da URL e devolve os bytes, ou None se falhar."""
    headers = {"User-Agent": "Mozilla/5.0 (compatible; OrionBot/1.0)"}
    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status == 200:
                    return await resp.read()
    except Exception:
        pass
    return None


# ── Campos que aceitam imagem (URL ou upload directo) ──────
IMAGE_FIELDS = {"avatar_url", "banner_url"}


# ── Embed principal ────────────────────────────────────────

def build_appearance_embed(
    guild: discord.Guild,
    bot: Any,
    data: dict[str, Any],
    member: discord.Member | discord.User | None = None,
) -> discord.Embed:
    icon    = guild.icon.url if guild.icon else None
    color   = _color_from_hex(data.get("embed_color"))
    enabled = data.get("enabled", True)
    display = member.display_name if member else "Administrador"

    status_line = "Modulo activo" if enabled else "Modulo desactivado"

    e = discord.Embed(
        title="Aparencia do Bot",
        color=color,
        timestamp=discord.utils.utcnow(),
    )

    # Icone do bot no canto superior direito
    # Prioriza o avatar configurado para este servidor, senao usa o global
    avatar_config = data.get("avatar_url")
    if avatar_config:
        e.set_thumbnail(url=avatar_config)
    elif bot.user and bot.user.display_avatar:
        e.set_thumbnail(url=bot.user.display_avatar.url)

    # Descricao com saudacao ao utilizador
    e.description = (
        f"**{status_line}**\n"
        "```\n"
        f"Ola, {display}! Gerencie a identidade visual do bot.\n"
        "Use os botoes abaixo para editar cada campo.\n"
        "```"
    )

    # Configuracoes actuais em tempo real
    e.add_field(
        name="Configuracoes actuais",
        value=(
            "```yaml\n"
            f"prefixo    : {data.get('prefix')    or 'nao definido'}\n"
            f"cor embed  : {data.get('embed_color') or 'nao definida'}\n"
            f"nickname   : {data.get('nickname')  or 'nao definido'}\n"
            "```"
        ),
        inline=False,
    )

    # Link do banner salvo no config (se existir)
    banner_config = data.get("banner_url")
    if banner_config:
        e.add_field(
            name="Banner configurado",
            value=f"[Ver banner]({banner_config})",
            inline=False,
        )
    else:
        e.add_field(
            name="Banner configurado",
            value="`nao definido`",
            inline=False,
        )

    # Banner fixo do painel como imagem central
    if PANEL_BANNER_URL:
        e.set_image(url=PANEL_BANNER_URL)

    e.set_footer(text=f"{guild.name}  •  Aparencia", icon_url=icon)
    return e


# ── Rotulos e validacoes dos campos ────────────────────────

FIELD_LABELS: dict[str, str] = {
    "prefix":      "prefixo do bot",
    "embed_color": "cor dos embeds (formato: #FF5733)",
    "avatar_url":  "URL do avatar (link direto para imagem)",
    "banner_url":  "URL do banner (link direto para imagem)",
    "nickname":    "novo nickname do bot",
}

FIELD_VALIDATE: dict[str, str] = {
    "prefix":      "prefix",
    "embed_color": "hex",
    "avatar_url":  "url",
    "banner_url":  "url",
}


def _normalize_hex(value: str) -> str:
    cleaned = value.lstrip("#").upper()
    if len(cleaned) == 3:
        cleaned = "".join(ch * 2 for ch in cleaned)
    return f"#{cleaned}"


def _is_valid_prefix(value: str) -> bool:
    stripped = value.strip()
    if not stripped or len(stripped) > 8:
        return False
    if stripped.startswith(("<@", "@", "#")):
        return False
    return True


# ── Botao generico de campo ────────────────────────────────

class _FieldButton(discord.ui.Button):
    def __init__(self, label: str, field: str, style: discord.ButtonStyle, row: int) -> None:
        super().__init__(label=label, style=style, row=row)
        self.field = field

    async def callback(self, interaction: discord.Interaction) -> None:
        view: AppearanceView = self.view  # type: ignore[assignment]
        field_label = FIELD_LABELS.get(self.field, self.field)
        is_image    = self.field in IMAGE_FIELDS

        # Instrucao diferente conforme o campo aceita imagem ou nao
        if is_image:
            instrucao = (
                f"Ola, {interaction.user.mention}! "
                f"Envia o **{field_label}**:\n"
                f"> Podes **enviar uma imagem directamente** no chat "
                f"ou colar um **link directo** (ex: `https://i.imgur.com/...`).\n"
                f"> Tens **{INPUT_TIMEOUT}s** para responder. "
                f"Digite `cancelar` para abortar."
            )
        else:
            instrucao = (
                f"Ola, {interaction.user.mention}! "
                f"Digite o **{field_label}** no chat.\n"
                f"> Tens **{INPUT_TIMEOUT}s** para responder. "
                f"Digite `cancelar` para abortar."
            )

        prompt = await interaction.channel.send(instrucao)  # type: ignore[union-attr]
        await interaction.response.defer()

        def check(m: discord.Message) -> bool:
            return (
                m.author.id == interaction.user.id
                and m.channel.id == interaction.channel_id  # type: ignore[union-attr]
                and (bool(m.content.strip()) or bool(m.attachments))
            )

        try:
            msg: discord.Message = await view.bot.wait_for(
                "message", check=check, timeout=INPUT_TIMEOUT
            )
        except asyncio.TimeoutError:
            await prompt.delete()
            await interaction.followup.send(
                "Tempo esgotado. Nenhuma alteracao foi feita.", ephemeral=True
            )
            return

        try:
            await prompt.delete()
            await msg.delete()
        except discord.HTTPException:
            pass

        raw_content = msg.content.strip()

        if raw_content.lower() == "cancelar":
            await interaction.followup.send("Operacao cancelada.", ephemeral=True)
            return

        # ── Resolucao do valor final para campos de imagem ────
        if is_image:
            if msg.attachments:
                # Upload directo: usa o URL do attachment do Discord
                content_value = msg.attachments[0].url
            elif _is_valid_url(raw_content):
                # Link colado manualmente
                content_value = raw_content
            else:
                await interaction.followup.send(
                    "Envia uma imagem directamente no chat ou cola um link valido "
                    "que comece com `http://` ou `https://`.",
                    ephemeral=True,
                )
                return
        else:
            content_value = raw_content
            validation = FIELD_VALIDATE.get(self.field)
            if validation == "prefix" and not _is_valid_prefix(content_value):
                await interaction.followup.send(
                    "Prefixo invalido. Use ate 8 caracteres (ex: `!`, `np!`, `?`).",
                    ephemeral=True,
                )
                return
            if validation == "hex" and not _is_valid_hex(content_value):
                await interaction.followup.send(
                    "Cor invalida. Use o formato `#RRGGBB` (ex: `#FF5733`).", ephemeral=True
                )
                return
            if validation == "hex":
                content_value = _normalize_hex(content_value)
            if validation == "url" and not _is_valid_url(content_value):
                await interaction.followup.send(
                    "URL invalida. Certifica-te que comeca com `http://` ou `https://`.", ephemeral=True
                )
                return

        # Guarda o valor no config
        await view.save_field(self.field, content_value)

        # Aplica imediatamente no Discord (avatar, banner, nickname)
        apply_error = await view._apply_instantly(self.field, content_value, interaction.guild)
        if apply_error:
            await interaction.followup.send(
                f"**{field_label.capitalize()}** guardado, mas nao foi possivel aplicar: {apply_error}",
                ephemeral=True,
            )
        elif self.field == "prefix":
            await interaction.followup.send(
                f"**Prefixo** actualizado para `{content_value}`. "
                f"Os comandos passam a usar `{content_value}menu`, `{content_value}ajuda`, etc. "
                f"O prefixo anterior deixa de funcionar neste servidor.",
                ephemeral=True,
            )
        elif self.field == "embed_color":
            await interaction.followup.send(
                f"**Cor dos embeds** actualizada para `{content_value}`. "
                "As proximas mensagens do bot neste servidor usarao esta cor nos embeds.",
                ephemeral=True,
            )
        elif self.field == "avatar_url":
            guild = interaction.guild
            if guild is not None and guild.premium_tier >= 2:
                await interaction.followup.send(
                    "Avatar actualizado neste servidor (Boost Nivel 2 detectado).",
                    ephemeral=True,
                )
            else:
                await interaction.followup.send(
                    "Avatar guardado. Como o servidor nao tem Boost Nivel 2, "
                    "o avatar sera usado via webhook nas mensagens do bot neste servidor.",
                    ephemeral=True,
                )
        else:
            await interaction.followup.send(
                f"**{field_label.capitalize()}** actualizado com sucesso!", ephemeral=True
            )

        view._config = view.bot.get_guild_config(view.guild.id)
        data  = _get_section(view._config)
        embed = build_appearance_embed(view.guild, view.bot, data, interaction.user)
        view._build_buttons()

        try:
            await interaction.message.edit(embed=embed, view=view)  # type: ignore[union-attr]
        except discord.HTTPException:
            pass


# ── Botao de toggle (activar / desactivar modulo) ──────────

class _ToggleButton(discord.ui.Button):
    def __init__(self, label: str, style: discord.ButtonStyle, row: int) -> None:
        super().__init__(label=label, style=style, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: AppearanceView = self.view  # type: ignore[assignment]
        data    = _get_section(view._config)
        new_val = not data.get("enabled", True)
        await view.save_field("enabled", new_val)
        await view.refresh(interaction)


# ── View principal ─────────────────────────────────────────

class AppearanceView(SectionConfigView):

    def __init__(
        self,
        bot: Any,
        owner_id: int,
        module_slug: str,
        guild: discord.Guild,
        config: Any,
        member: discord.Member | discord.User | None = None,
    ) -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            section=SECTION,
            title=TITLE,
            description=DESCRIPTION,
            defaults=DEFAULTS,
        )
        self.guild   = guild
        self._config = config
        self._member = member
        self._build_buttons()

    def _build_buttons(self) -> None:
        # Preserva botoes de navegacao antes de reconstruir
        # (Voltar e Inicio sao adicionados externamente pelo central_menu)
        nav_buttons = [
            item for item in self.children
            if isinstance(item, discord.ui.Button)
            and item.label in ("Voltar", "Inicio")
        ]

        self.clear_items()
        data         = _get_section(self._config)
        enabled      = data.get("enabled", True)
        toggle_label = "Desactivar modulo" if enabled else "Activar modulo"
        toggle_style = discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success

        self.add_item(_FieldButton("Prefixo",     "prefix",      discord.ButtonStyle.primary,   row=0))
        self.add_item(_FieldButton("Cor embed",   "embed_color", discord.ButtonStyle.primary,   row=0))
        self.add_item(_FieldButton("Nickname",    "nickname",    discord.ButtonStyle.primary,   row=0))
        self.add_item(_FieldButton("Avatar URL",  "avatar_url",  discord.ButtonStyle.secondary, row=1))
        self.add_item(_FieldButton("Banner URL",  "banner_url",  discord.ButtonStyle.secondary, row=1))
        self.add_item(_ToggleButton(toggle_label, toggle_style,                                  row=1))

        # Restaura botoes de navegacao na row 2
        for btn in nav_buttons:
            btn.row = 2
            self.add_item(btn)

    async def _apply_instantly(
        self,
        field: str,
        value: str,
        guild: discord.Guild | None,
    ) -> str | None:
        """
        Aplica a mudança imediatamente no Discord.

        - avatar_url : se o servidor tiver Boost Nivel 2 → guild.me.edit(avatar=bytes)
                       caso contrario → guardado no config e usado via webhook em guild_send()
        - banner_url : apenas validacao e guardado no config, exibido nos embeds
        - nickname   : alterado apenas neste servidor via guild.me.edit()

        Devolve None em caso de sucesso, ou uma string com o erro.
        """
        try:
            if field == "avatar_url":
                image_bytes = await _fetch_image_bytes(value)
                if image_bytes is None:
                    return "nao foi possivel aceder a imagem — verifica se o link esta correcto e publico"

                # Verifica se o servidor tem Boost Nivel 2 (premium_tier >= 2)
                if guild is not None and guild.premium_tier >= 2:
                    # Nivel 2 — API do Discord permite avatar por servidor
                    await guild.me.edit(avatar=image_bytes)
                # Nivel inferior — avatar guardado no config e aplicado via webhook (guild_send)
                # Nenhuma accao adicional necessaria aqui

            elif field == "banner_url":
                # Apenas validacao — o banner e usado nos embeds, nao na conta do bot
                image_bytes = await _fetch_image_bytes(value)
                if image_bytes is None:
                    return "nao foi possivel aceder a imagem — verifica se o link esta correcto e publico"

            elif field == "nickname" and guild is not None:
                # Nickname apenas neste servidor
                await guild.me.edit(nick=value)

        except discord.Forbidden:
            return "sem permissoes suficientes para aplicar esta alteracao"
        except discord.HTTPException as e:
            return f"erro do Discord: {e.text}"
        except Exception as e:
            return str(e)

        return None

    async def refresh(self, interaction: discord.Interaction) -> None:
        self._config = self.bot.get_guild_config(self.guild.id)
        data  = _get_section(self._config)
        embed = build_appearance_embed(self.guild, self.bot, data, interaction.user)
        self._build_buttons()
        await interaction.response.edit_message(embed=embed, view=self)

    async def save_field(self, key: str, value: Any) -> None:
        cfg          = self.bot.get_guild_config(self.guild.id)
        current      = {**DEFAULTS, **cfg.get(SECTION, {})}
        current[key] = value
        self.bot.update_guild_config(self.guild.id, SECTION, current)

        if key == "prefix":
            self.bot.update_guild_config(self.guild.id, "prefix", value)
        elif key == "embed_color" and isinstance(value, str):
            try:
                from bot.embed import parse_color

                color_int = parse_color(value)
                self.bot.update_guild_config(self.guild.id, "embed_color", color_int)
            except ValueError:
                pass


# ── Entry-points exigidos pelo menu central ────────────────

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
) -> tuple[discord.Embed, AppearanceView]:
    data  = _get_section(config)
    embed = build_appearance_embed(guild, bot, data)
    view  = AppearanceView(bot, guild.owner_id or 0, "aparencia", guild, config)
    return embed, view


class ConfigView(AppearanceView):
    """Alias exigido pelo menu central."""

    def __init__(self, bot: Any, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            guild=None,   # type: ignore[arg-type]
            config=None,
        )