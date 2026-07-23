from __future__ import annotations

# ===========================================================================
# config_random.py — Sistema de Random Images (Gifs / Icons / Banners)
# ===========================================================================
# Fluxo:
#   1. Painel de config define 3 canais: Gifs, Icons e Banners
#   2. Staff alimenta o "estoque" de cada categoria colando links (um por
#      linha) através dos botões "Adicionar Gifs / Icons / Banners"
#   3. Quando ativado, uma tarefa em background roda a cada 3 minutos e
#      envia UMA imagem aleatória de cada categoria (se configurada e com
#      estoque) no respectivo canal
# ===========================================================================

import copy
import logging
import random

import discord
from discord.ext import commands, tasks

from bot.utils.panels import SectionConfigView, build_section_panel

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Metadados
# ---------------------------------------------------------------------------

MENU_INFO = {"name": "Random", "description": "Sistema de Random Images (Gifs / Icons / Banners)"}

SECTION     = "random"
TITLE       = "Random Images"
DESCRIPTION = "Envia gifs, icons e banners aleatórios nos canais configurados."

POST_INTERVAL_MINUTES = 3

DEFAULTS: dict = {
    "enabled":           False,
    "gif_channel_id":    None,
    "icon_channel_id":   None,
    "banner_channel_id": None,
    "gif_urls":          [],   # estoque de links de gifs
    "icon_urls":         [],   # estoque de links de icons
    "banner_urls":       [],   # estoque de links de banners
}

# (cfg_key do canal, cfg_key do estoque, rótulo, cor do embed)
_CATEGORIES = (
    ("gif_channel_id",    "gif_urls",    "Gif",    0xE91E63),
    ("icon_channel_id",   "icon_urls",   "Icon",   0x3498DB),
    ("banner_channel_id", "banner_urls", "Banner", 0x2ECC71),
)

# ---------------------------------------------------------------------------
# Helpers de config
# ---------------------------------------------------------------------------

def _cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    sec  = full.setdefault(SECTION, {})
    for k, v in DEFAULTS.items():
        sec.setdefault(k, copy.deepcopy(v))
    return sec


def _save(bot) -> None:
    bot.save_guild_config()


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    return interaction.user.id == owner_id


def _fmt_ch(guild: discord.Guild, ch_id: int | None) -> str:
    if not ch_id:
        return "Nenhum"
    ch = guild.get_channel(ch_id)
    return ch.mention if ch else "`Canal removido`"


# ---------------------------------------------------------------------------
# Painel principal
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg     = _cfg(bot, guild.id)
    enabled = cfg["enabled"]

    embed = discord.Embed(
        title=f"{guild.name} - Área de GIFs",
        description=f"__**Random Images - {guild.name}**__",
        color=0xFFFFFF,
    )
    embed.add_field(
        name="Informações:",
        value=(
            f"Estado: {'🟢 (Ativado)' if enabled else '🔴 (Desativado)'}\n"
            f"Gif: {_fmt_ch(guild, cfg['gif_channel_id'])} (`{len(cfg['gif_urls'])}` links)\n"
            f"Icon: {_fmt_ch(guild, cfg['icon_channel_id'])} (`{len(cfg['icon_urls'])}` links)\n"
            f"Banner: {_fmt_ch(guild, cfg['banner_channel_id'])} (`{len(cfg['banner_urls'])}` links)"
        ),
        inline=False,
    )
    embed.add_field(
        name="ℹ️ __Observações:__",
        value=(
            "Após ativo, **será enviado icons, gifs ou banners aleatórios** para os canais setados!\n"
            f"Um novo envio acontece a cada **{POST_INTERVAL_MINUTES} minutos** para cada canal configurado."
        ),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=f"{guild.name} ©", icon_url=guild.icon.url if guild.icon else None)
    return embed


# ===========================================================================
# Select nativo de canal (Setar Gifs / Icons / Banners)
# ===========================================================================

class _ChannelPickSelect(discord.ui.ChannelSelect):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg_key: str) -> None:
        super().__init__(
            placeholder="Selecione o canal...",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=1,
        )
        self._bot         = bot
        self._owner_id    = owner_id
        self._module_slug = module_slug
        self._cfg_key     = cfg_key

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=False)

        channel = self.values[0]
        cfg     = _cfg(self._bot, interaction.guild_id)
        cfg[self._cfg_key] = channel.id
        _save(self._bot)

        embed = await build_panel(interaction.guild, self._bot, {})
        await interaction.edit_original_response(
            embed=embed,
            view=ConfigView(self._bot, self._owner_id, self._module_slug),
        )


class _ChannelPickView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg_key: str) -> None:
        super().__init__(timeout=120)
        self.add_item(_ChannelPickSelect(bot, owner_id, module_slug, cfg_key))


class _BtnSetarCanal(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg_key: str, label: str, plural: str) -> None:
        super().__init__(label=f"Setar {plural}", style=discord.ButtonStyle.secondary, row=1)
        self._bot         = bot
        self._owner_id    = owner_id
        self._module_slug = module_slug
        self._cfg_key     = cfg_key
        self._plural      = plural

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        view = _ChannelPickView(self._bot, self._owner_id, self._module_slug, self._cfg_key)
        await interaction.response.send_message(
            f"Selecione o canal de texto para **{self._plural}**.",
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Modal para adicionar links ao estoque (Gifs / Icons / Banners)
# ===========================================================================

class _AddLinksModal(discord.ui.Modal):
    links = discord.ui.TextInput(
        label="Links (um por linha)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=4000,
        placeholder="https://exemplo.com/img1.gif\nhttps://exemplo.com/img2.png",
    )

    def __init__(self, bot, owner_id: int, module_slug: str, pool_key: str, plural: str) -> None:
        super().__init__(title=f"Adicionar {plural}")
        self._bot         = bot
        self._owner_id    = owner_id
        self._module_slug = module_slug
        self._pool_key    = pool_key
        self._plural      = plural

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=False)

        urls = [u.strip() for u in (self.links.value or "").splitlines() if u.strip()]
        if not urls:
            await interaction.followup.send("Nenhum link válido fornecido.", ephemeral=True)
            return

        cfg  = _cfg(self._bot, interaction.guild_id)
        pool = cfg.setdefault(self._pool_key, [])
        added = 0
        for u in urls:
            if u not in pool:
                pool.append(u)
                added += 1
        _save(self._bot)

        embed = await build_panel(interaction.guild, self._bot, {})
        await interaction.edit_original_response(
            embed=embed,
            view=ConfigView(self._bot, self._owner_id, self._module_slug),
        )
        await interaction.followup.send(
            f"{added} link(s) de {self._plural} adicionado(s) ao estoque.", ephemeral=True
        )


class _BtnAdicionarLinks(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, pool_key: str, plural: str) -> None:
        super().__init__(label=f"Adicionar {plural}", style=discord.ButtonStyle.secondary, row=2)
        self._bot         = bot
        self._owner_id    = owner_id
        self._module_slug = module_slug
        self._pool_key    = pool_key
        self._plural      = plural

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.send_modal(
            _AddLinksModal(self._bot, self._owner_id, self._module_slug, self._pool_key, self._plural)
        )


# ===========================================================================
# Botões Ativar / Desativar / Resetar
# ===========================================================================

class _BtnToggle(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        enabled = cfg.get("enabled", False)
        super().__init__(
            label="Desativar" if enabled else "Ativar",
            style=discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success,
            row=1,
        )
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(self._bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(self._bot)
        embed = await build_panel(interaction.guild, self._bot, {})
        await interaction.edit_original_response(
            embed=embed, view=ConfigView(self._bot, self._owner_id, self._module_slug)
        )


class _BtnResetar(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=2)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.defer()
        full = self._bot.get_guild_config(interaction.guild_id)
        full[SECTION] = copy.deepcopy(DEFAULTS)
        _save(self._bot)
        embed = await build_panel(interaction.guild, self._bot, {})
        await interaction.edit_original_response(
            embed=embed, view=ConfigView(self._bot, self._owner_id, self._module_slug)
        )


# ===========================================================================
# ConfigView — painel de configuração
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
        self._build_buttons()

    def _build_buttons(self) -> None:
        guild_id = getattr(self.bot, "_last_guild_id", None)
        cfg: dict = {}
        if guild_id:
            cfg = _cfg(self.bot, guild_id)

        # Row 1 — toggle + definir canais
        self.add_item(_BtnToggle(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnSetarCanal(self.bot, self.owner_id, self.module_slug, "gif_channel_id", "Gif", "Gifs"))
        self.add_item(_BtnSetarCanal(self.bot, self.owner_id, self.module_slug, "icon_channel_id", "Icon", "Icons"))
        self.add_item(_BtnSetarCanal(self.bot, self.owner_id, self.module_slug, "banner_channel_id", "Banner", "Banners"))

        # Row 2 — alimentar estoque + resetar
        self.add_item(_BtnAdicionarLinks(self.bot, self.owner_id, self.module_slug, "gif_urls", "Gifs"))
        self.add_item(_BtnAdicionarLinks(self.bot, self.owner_id, self.module_slug, "icon_urls", "Icons"))
        self.add_item(_BtnAdicionarLinks(self.bot, self.owner_id, self.module_slug, "banner_urls", "Banners"))
        self.add_item(_BtnResetar(self.bot, self.owner_id, self.module_slug))


# ===========================================================================
# Cog — tarefa em background que posta imagens aleatórias a cada N minutos
# ===========================================================================

class RandomCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.poster_loop.start()

    async def cog_unload(self) -> None:
        self.poster_loop.cancel()

    @tasks.loop(minutes=POST_INTERVAL_MINUTES)
    async def poster_loop(self) -> None:
        for guild in list(self.bot.guilds):
            try:
                cfg = _cfg(self.bot, guild.id)
            except Exception as exc:
                log.error("random.poster_loop: erro ao carregar config de %s: %s", guild.id, exc)
                continue

            if not cfg.get("enabled"):
                continue

            for ch_key, pool_key, label, color in _CATEGORIES:
                ch_id = cfg.get(ch_key)
                pool  = cfg.get(pool_key) or []
                if not ch_id or not pool:
                    continue

                channel = guild.get_channel(ch_id)
                if not isinstance(channel, discord.TextChannel):
                    continue

                url = random.choice(pool)
                embed = discord.Embed(color=color)
                embed.set_image(url=url)
                embed.set_footer(text=f"{label} aleatório")

                try:
                    await channel.send(embed=embed)
                except discord.HTTPException as exc:
                    log.warning("random.poster_loop: falha ao enviar %s em %s: %s", label, channel, exc)

    @poster_loop.before_loop
    async def _before_poster_loop(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(RandomCog(bot))
