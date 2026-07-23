from __future__ import annotations

# ---------------------------------------------------------------------------
# config_postador.py — Auto Postador de Icons e GIFs (Pinterest via Google CSE)
# ---------------------------------------------------------------------------
# Requer no .env:
#   GOOGLE_CSE_API_KEY=sua_chave_aqui
#   GOOGLE_CSE_CX=seu_cx_aqui
#
# Instalar dependência extra:
#   pip install aiohttp aiosqlite
# ---------------------------------------------------------------------------

import asyncio
import logging
import os
import sqlite3
from pathlib import Path

import aiohttp
import discord
from discord.ext import commands, tasks

from bot.utils.panels import SectionConfigView, build_section_panel

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Metadados do módulo
# ---------------------------------------------------------------------------

MENU_INFO = {"name": "Auto Postador", "description": "Auto postador de icons e GIFs"}

SECTION = "postador"
TITLE = "Postador Automático"
DESCRIPTION = "Posta icons e GIFs automaticamente nos canais configurados."

DEFAULTS: dict = {
    "enabled": False,
    # Canais gerais
    "ch_masc_icons": None,
    "ch_fem_icons": None,
    "ch_fem_gifs": None,
    "ch_masc_gifs": None,
    "ch_banners": None,
    # Canais de animes
    "ch_masc_icons_animes": None,
    "ch_fem_icons_animes": None,
    "ch_masc_gifs_animes": None,
    "ch_fem_gifs_animes": None,
}

# ---------------------------------------------------------------------------
# Termos de busca por categoria
# ---------------------------------------------------------------------------

SEARCH_TERMS: dict[str, str] = {
    "ch_masc_icons":        "anime boy icon site:pinterest.com/pin/",
    "ch_fem_icons":         "anime girl icon site:pinterest.com/pin/",
    "ch_fem_gifs":          "anime girl gif site:pinterest.com/pin/",
    "ch_masc_gifs":         "anime boy gif site:pinterest.com/pin/",
    "ch_banners":           "anime banner discord site:pinterest.com/pin/",
    "ch_masc_icons_animes": "anime icon masculino aesthetic site:pinterest.com/pin/",
    "ch_fem_icons_animes":  "anime icon feminino aesthetic site:pinterest.com/pin/",
    "ch_masc_gifs_animes":  "anime gif masculino aesthetic site:pinterest.com/pin/",
    "ch_fem_gifs_animes":   "anime gif feminino aesthetic site:pinterest.com/pin/",
}

# Nomes legíveis para exibição no painel
CHANNEL_LABELS: dict[str, str] = {
    "ch_masc_icons":        "Masc-Icons",
    "ch_fem_icons":         "Fem-Icons",
    "ch_fem_gifs":          "Fem-Gifs",
    "ch_masc_gifs":         "Masc-Gifs",
    "ch_banners":           "Banners",
    "ch_masc_icons_animes": "Masc-Icons-Animes",
    "ch_fem_icons_animes":  "Fem-Icons-Animes",
    "ch_masc_gifs_animes":  "Masc-Gifs-Animes",
    "ch_fem_gifs_animes":   "Fem-Gifs-Animes",
}

# ---------------------------------------------------------------------------
# Banco de dados SQLite
# ---------------------------------------------------------------------------

DB_PATH = Path("data/postador_images.db")


def _get_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS images (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            categoria TEXT    NOT NULL,
            url       TEXT    NOT NULL,
            enviado   INTEGER NOT NULL DEFAULT 0,
            UNIQUE(categoria, url)
        )
    """)
    conn.commit()
    return conn


def db_insert_urls(categoria: str, urls: list[str]) -> int:
    """Insere URLs novas (ignora duplicatas). Retorna quantas foram inseridas."""
    conn = _get_db()
    inserted = 0
    for url in urls:
        try:
            conn.execute(
                "INSERT INTO images (categoria, url) VALUES (?, ?)",
                (categoria, url),
            )
            inserted += 1
        except sqlite3.IntegrityError:
            pass  # duplicata, ignora
    conn.commit()
    conn.close()
    return inserted


def db_next_url(categoria: str) -> str | None:
    """Retorna a URL mais antiga não enviada e já marca como enviada."""
    conn = _get_db()
    row = conn.execute(
        "SELECT id, url FROM images WHERE categoria = ? AND enviado = 0 ORDER BY id ASC LIMIT 1",
        (categoria,),
    ).fetchone()
    if row:
        conn.execute("UPDATE images SET enviado = 1 WHERE id = ?", (row[0],))
        conn.commit()
    conn.close()
    return row[1] if row else None


def db_count_pending(categoria: str) -> int:
    conn = _get_db()
    n = conn.execute(
        "SELECT COUNT(*) FROM images WHERE categoria = ? AND enviado = 0",
        (categoria,),
    ).fetchone()[0]
    conn.close()
    return n


# ---------------------------------------------------------------------------
# Google Custom Search — coleta de URLs
# ---------------------------------------------------------------------------

GOOGLE_API_KEY = os.getenv("GOOGLE_CSE_API_KEY", "")
GOOGLE_CX      = os.getenv("GOOGLE_CSE_CX", "")
_CSE_URL       = "https://www.googleapis.com/customsearch/v1"


async def _fetch_google_images(query: str, start: int = 1) -> list[str]:
    """Faz uma chamada à API Google Custom Search e retorna URLs de imagens."""
    if not GOOGLE_API_KEY or not GOOGLE_CX:
        log.warning("GOOGLE_CSE_API_KEY ou GOOGLE_CSE_CX não configurados.")
        return []

    params = {
        "key":        GOOGLE_API_KEY,
        "cx":         GOOGLE_CX,
        "q":          query,
        "searchType": "image",
        "num":        10,   # máximo por chamada
        "start":      start,
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(_CSE_URL, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    log.error("Google CSE retornou status %d", resp.status)
                    return []
                data = await resp.json()
                return [item["link"] for item in data.get("items", [])]
    except Exception as exc:
        log.error("Erro ao chamar Google CSE: %s", exc)
        return []


async def collect_images_for_category(categoria: str) -> int:
    """Busca até 50 imagens para a categoria e salva no banco. Retorna total inserido."""
    term = SEARCH_TERMS.get(categoria, "")
    if not term:
        return 0

    total = 0
    # Google CSE permite paginação via `start` (1, 11, 21, 31, 41)
    for start in (1, 11, 21, 31, 41):
        urls = await _fetch_google_images(term, start=start)
        if not urls:
            break
        total += db_insert_urls(categoria, urls)
        await asyncio.sleep(0.5)  # respeitar rate limit

    return total


# ---------------------------------------------------------------------------
# Helpers de painel
# ---------------------------------------------------------------------------


def _fmt_channel(guild: discord.Guild, ch_id: int | None) -> str:
    if not ch_id:
        return "`Não definido.`"
    ch = guild.get_channel(ch_id)
    return ch.mention if ch else "`Canal removido`"


def _state_emoji(enabled: bool) -> str:
    return "🔴" if not enabled else "🟢"


# ---------------------------------------------------------------------------
# build_panel
# ---------------------------------------------------------------------------


async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = {**DEFAULTS, **config.get(SECTION, {})}
    enabled = cfg["enabled"]

    embed = discord.Embed(title=TITLE, description=DESCRIPTION, color=0xFFFFFF)
    embed.add_field(
        name="Informações:",
        value=(
            f"Estado: {_state_emoji(enabled)} ({'Ativado' if enabled else 'Desativado'})\n"
            f"Masc-Icons: {_fmt_channel(guild, cfg['ch_masc_icons'])}\n"
            f"Fem-Icons: {_fmt_channel(guild, cfg['ch_fem_icons'])}\n"
            f"Fem-Gifs: {_fmt_channel(guild, cfg['ch_fem_gifs'])}\n"
            f"Masc-Gifs: {_fmt_channel(guild, cfg['ch_masc_gifs'])}\n"
            f"Banners: {_fmt_channel(guild, cfg['ch_banners'])}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Observações:",
        value=(
            "Após ativo, o postador irá começar a **enviar icons ou gifs** nos "
            "canais setados, de acordo com o gênero."
        ),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(
        text=f"{guild.name} ©",
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


def _build_animes_embed(guild: discord.Guild, cfg: dict) -> discord.Embed:
    embed = discord.Embed(title="Postador Automático — Animes", color=0xFFFFFF)
    embed.add_field(
        name="Informações:",
        value=(
            f"Masc-Icons-Animes: {_fmt_channel(guild, cfg['ch_masc_icons_animes'])}\n"
            f"Fem-Icons-Animes: {_fmt_channel(guild, cfg['ch_fem_icons_animes'])}\n"
            f"Masc-Gifs-Animes: {_fmt_channel(guild, cfg['ch_masc_gifs_animes'])}\n"
            f"Fem-Gifs-Animes: {_fmt_channel(guild, cfg['ch_fem_gifs_animes'])}"
        ),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(
        text=f"{guild.name} ©",
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


# ---------------------------------------------------------------------------
# View de seleção de canal (ephemeral, enviada no canal)
# ---------------------------------------------------------------------------


class ChannelSelectView(discord.ui.View):
    """View ephemeral com ChannelSelect para definir um canal de categoria."""

    def __init__(
        self,
        bot,
        owner_id: int,
        module_slug: str,
        cfg_key: str,
        label: str,
        current_cfg: dict,
        guild_id: int,
        panel_message: discord.Message,
    ) -> None:
        super().__init__(timeout=60)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._cfg_key = cfg_key
        self._current_cfg = current_cfg
        self._guild_id = guild_id
        self._panel_message = panel_message
        self.add_item(_ChannelSelectItem(label))

    async def _save_and_refresh(self, interaction: discord.Interaction, channel_id: int | None) -> None:
        cfg = dict(self._current_cfg)
        cfg[self._cfg_key] = channel_id

        full_config = self._bot.get_guild_config(self._guild_id)
        full_config.setdefault(SECTION, {}).update(cfg)
        self._bot.save_guild_config()

        guild = interaction.guild
        new_cfg = {**DEFAULTS, **full_config.get(SECTION, {})}

        # Decide qual embed atualizar no painel principal
        is_animes = self._cfg_key.endswith("_animes")
        if is_animes:
            embed = _build_animes_embed(guild, new_cfg)
            view = _AnimesView(self._bot, self._owner_id, self._module_slug, new_cfg, self._panel_message)
        else:
            embed = await build_panel(guild, self._bot, full_config)
            view = ConfigView(self._bot, self._owner_id, self._module_slug)

        try:
            await self._panel_message.edit(embed=embed, view=view)
        except discord.HTTPException:
            pass

        await interaction.response.edit_message(
            content="Canal configurado com sucesso.",
            view=None,
        )


class _ChannelSelectItem(discord.ui.ChannelSelect):
    def __init__(self, label: str) -> None:
        super().__init__(
            placeholder=f"Selecione o canal de texto para {label}.",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=1,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ChannelSelectView = self.view  # type: ignore
        if interaction.user.id != view._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        channel = self.values[0]
        await view._save_and_refresh(interaction, channel.id)


# ---------------------------------------------------------------------------
# Botão genérico de configurar canal
# ---------------------------------------------------------------------------


class _BtnSetChannel(discord.ui.Button):
    def __init__(
        self,
        label: str,
        cfg_key: str,
        bot,
        owner_id: int,
        module_slug: str,
        cfg: dict,
        panel_message_ref: list,  # lista mutável com [message] para referência tardia
        row: int,
    ) -> None:
        super().__init__(label=label, style=discord.ButtonStyle.secondary, row=row)
        self._cfg_key = cfg_key
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._cfg = cfg
        self._panel_message_ref = panel_message_ref

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return

        panel_msg = self._panel_message_ref[0] if self._panel_message_ref else None
        label = CHANNEL_LABELS.get(self._cfg_key, self._cfg_key)

        select_view = ChannelSelectView(
            bot=self._bot,
            owner_id=self._owner_id,
            module_slug=self._module_slug,
            cfg_key=self._cfg_key,
            label=label,
            current_cfg=self._cfg,
            guild_id=interaction.guild_id,
            panel_message=panel_msg,
        )
        await interaction.response.send_message(
            embed=discord.Embed(
                description=f"Selecione o canal de texto para **{label}**.",
                color=0xFFFFFF,
            ),
            view=select_view,
            ephemeral=True,
        )


# ---------------------------------------------------------------------------
# View do subpainel Animes
# ---------------------------------------------------------------------------


class _AnimesView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict, panel_message: discord.Message) -> None:
        super().__init__(timeout=300)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._cfg = cfg
        self._panel_message = panel_message

        ref = [panel_message]
        for key in ("ch_masc_icons_animes", "ch_fem_icons_animes", "ch_masc_gifs_animes", "ch_fem_gifs_animes"):
            self.add_item(_BtnSetChannel(
                label=CHANNEL_LABELS[key],
                cfg_key=key,
                bot=bot,
                owner_id=owner_id,
                module_slug=module_slug,
                cfg=cfg,
                panel_message_ref=ref,
                row=1,
            ))


# ---------------------------------------------------------------------------
# ConfigView principal
# ---------------------------------------------------------------------------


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
        self._panel_message_ref: list = []  # preenchido após envio da mensagem
        self._build_buttons()

    def _build_buttons(self) -> None:
        guild_id = getattr(self.bot, "_last_guild_id", None)
        cfg: dict = {}
        if guild_id:
            full = self.bot.get_guild_config(guild_id)
            cfg = {**DEFAULTS, **full.get(SECTION, {})}

        enabled = cfg.get("enabled", False)
        ref = self._panel_message_ref

        # Row 1 — Ativar/Desativar + canais gerais (até 3 por row para caber nav buttons)
        self.add_item(_BtnToggle(self.bot, self.owner_id, self.module_slug, cfg))

        for key in ("ch_masc_icons", "ch_fem_icons", "ch_fem_gifs"):
            self.add_item(_BtnSetChannel(
                label=CHANNEL_LABELS[key],
                cfg_key=key,
                bot=self.bot,
                owner_id=self.owner_id,
                module_slug=self.module_slug,
                cfg=cfg,
                panel_message_ref=ref,
                row=1,
            ))

        # Row 2 — mais canais gerais + setar animes + resetar
        for key in ("ch_masc_gifs", "ch_banners"):
            self.add_item(_BtnSetChannel(
                label=CHANNEL_LABELS[key],
                cfg_key=key,
                bot=self.bot,
                owner_id=self.owner_id,
                module_slug=self.module_slug,
                cfg=cfg,
                panel_message_ref=ref,
                row=2,
            ))

        self.add_item(_BtnSetarAnimes(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnResetar(self.bot, self.owner_id, self.module_slug))


# ---------------------------------------------------------------------------
# Botões da ConfigView
# ---------------------------------------------------------------------------


class _BtnToggle(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        enabled = cfg.get("enabled", False)
        super().__init__(
            label="Desativar" if enabled else "Ativar",
            style=discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success,
            row=1,
        )
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return

        await interaction.response.defer()

        cfg = dict(self._cfg)
        cfg["enabled"] = not cfg.get("enabled", False)

        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        full_config.setdefault(SECTION, {}).update(cfg)
        self._bot.save_guild_config()

        embed = await build_panel(guild, self._bot, full_config)
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        await interaction.edit_original_response(embed=embed, view=view)


class _BtnSetarAnimes(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Setar Animes", style=discord.ButtonStyle.secondary, row=2)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return

        await interaction.response.defer()

        guild = interaction.guild
        embed = _build_animes_embed(guild, self._cfg)

        # Pega a mensagem atual para poder editar depois das views de animes
        msg = await interaction.original_response()
        view = _AnimesView(self._bot, self._owner_id, self._module_slug, self._cfg, msg)
        await interaction.edit_original_response(embed=embed, view=view)


class _BtnResetar(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=2)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return

        await interaction.response.defer()

        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        full_config[SECTION] = dict(DEFAULTS)
        self._bot.save_guild_config()

        embed = await build_panel(guild, self._bot, full_config)
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        await interaction.edit_original_response(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Cog — tasks de coleta e postagem
# ---------------------------------------------------------------------------


class PostadorCog(commands.Cog):
    """Task loops: coleta imagens 1x por dia, posta a cada 5 s por canal."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._posting_lock = asyncio.Lock()

        # Inicia as tasks após o cog ser adicionado
        self.task_coletar.start()
        self.task_postar.start()

    def cog_unload(self) -> None:
        self.task_coletar.cancel()
        self.task_postar.cancel()

    # ------------------------------------------------------------------
    # Task de coleta — roda 1x por dia
    # ------------------------------------------------------------------

    @tasks.loop(hours=24)
    async def task_coletar(self) -> None:
        log.info("[Postador] Iniciando coleta diária de imagens...")
        for categoria in SEARCH_TERMS:
            try:
                n = await collect_images_for_category(categoria)
                log.info("[Postador] %s: +%d imagens novas", categoria, n)
            except Exception as exc:
                log.error("[Postador] Erro ao coletar %s: %s", categoria, exc)

    @task_coletar.before_loop
    async def _before_coletar(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------------
    # Task de postagem — roda a cada 5 segundos
    # ------------------------------------------------------------------

    @tasks.loop(seconds=5)
    async def task_postar(self) -> None:
        async with self._posting_lock:
            await self._postar_todos_servidores()

    @task_postar.before_loop
    async def _before_postar(self) -> None:
        await self.bot.wait_until_ready()

    async def _postar_todos_servidores(self) -> None:
        """Percorre todos os servidores configurados e posta 1 imagem por canal."""
        for guild in self.bot.guilds:
            try:
                full_config = self.bot.get_guild_config(guild.id)
                cfg: dict = {**DEFAULTS, **full_config.get(SECTION, {})}

                if not cfg.get("enabled"):
                    continue

                # Todos os mapeamentos cfg_key → channel_id
                canal_keys = [k for k in DEFAULTS if k.startswith("ch_")]

                for cfg_key in canal_keys:
                    ch_id = cfg.get(cfg_key)
                    if not ch_id:
                        continue

                    channel = guild.get_channel(ch_id)
                    if not isinstance(channel, discord.TextChannel):
                        continue

                    url = db_next_url(cfg_key)
                    if not url:
                        # Sem imagens pendentes — dispara coleta assíncrona
                        asyncio.create_task(self._coletar_categoria(cfg_key))
                        continue

                    try:
                        await channel.send(url)
                    except discord.HTTPException as exc:
                        log.warning("[Postador] Falha ao postar em %s: %s", channel.name, exc)

            except Exception as exc:
                log.error("[Postador] Erro no servidor %s: %s", guild.id, exc)

    async def _coletar_categoria(self, categoria: str) -> None:
        n = await collect_images_for_category(categoria)
        log.info("[Postador] Coleta sob demanda %s: +%d", categoria, n)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PostadorCog(bot))