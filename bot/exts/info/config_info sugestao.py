from __future__ import annotations

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView

# ---------------------------------------------------------------------------
# Metadados do modulo
# ---------------------------------------------------------------------------

MENU_INFO = {"name": "Sugestao", "description": "Sistema de Sugestao"}

SECTION = "suggestion"
TITLE = "Sistema de Sugestao"
DESCRIPTION = "Configure o canal onde as mensagens dos usuarios serao convertidas em sugestoes."

DEFAULTS: dict = {
    "enabled": False,
    "channel_id": None,
}

# Armazena em memoria os votos de cada sugestao (mensagem) ativa.
# suggestion_id (message_id) -> {"author_id": int, "positive": set[int], "negative": set[int], "thread_id": int | None}
_SUGGESTIONS: dict[int, dict] = {}


# ---------------------------------------------------------------------------
# Helpers de exibicao
# ---------------------------------------------------------------------------


def _fmt_channel(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "Nao foi definido."
    ch = guild.get_channel(channel_id)
    return ch.mention if ch else "Canal removido"


def _fmt_status(enabled: bool) -> str:
    return "<a:38899greenloading:1513667812088873073> (Ativado)" if enabled else "<a:31830redloading:1513667612230418494> (Desativado)"


async def _save(bot, guild_id: int, full_config: dict) -> None:
    """Salva a config do guild de forma compativel com diferentes assinaturas."""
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


def _calc_percent(positive: int, negative: int) -> float:
    total = positive + negative
    if total == 0:
        return 100.0
    return round((positive / total) * 100, 1)


# ---------------------------------------------------------------------------
# build_panel — painel de configuracao (segue o print 1)
# ---------------------------------------------------------------------------


async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = {**DEFAULTS, **config.get(SECTION, {})}
    enabled = cfg.get("enabled", False)

    embed = discord.Embed(
        title=f"Sistema de Sugestao - {guild.name}",
        color=0xFFFFFF,
    )
    embed.add_field(
        name="Informacoes",
        value=(
            f"**Status:** {_fmt_status(enabled)}\n"
            f"**Canal de Sugestao:** {_fmt_channel(guild, cfg.get('channel_id'))}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Observacoes",
        value=(
            "**Canal de Sugestoes:** O canal que voce escolher sera onde as "
            "mensagens dos usuarios serao convertidas em sugestoes.\n"
            "Certifique-se de que os usuarios saibam que suas mensagens "
            "serao transformadas e enviadas para o canal de sugestoes apropriado."
        ),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ---------------------------------------------------------------------------
# Modal de canal
# ---------------------------------------------------------------------------


class CanalModal(discord.ui.Modal, title="Configurar Canal de Sugestao"):
    canal = discord.ui.TextInput(
        label="Canal de Sugestao (ID ou #nome)",
        placeholder="Ex: 123456789012345678 ou deixe vazio para remover",
        required=False,
        max_length=30,
    )

    def __init__(self, bot, owner_id: int, module_slug: str, current_cfg: dict) -> None:
        super().__init__()
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._current_cfg = current_cfg

        if current_cfg.get("channel_id"):
            self.canal.default = str(current_cfg["channel_id"])

    @staticmethod
    def _resolve_channel(guild: discord.Guild, raw: str) -> int | None:
        raw = raw.strip().lstrip("<#").rstrip(">")
        if not raw:
            return None
        try:
            ch = guild.get_channel(int(raw))
            return ch.id if ch else None
        except ValueError:
            return None

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()

        guild = interaction.guild
        cfg = dict(self._current_cfg)
        cfg["channel_id"] = self._resolve_channel(guild, self.canal.value)

        full_config = self._bot.get_guild_config(guild.id)
        full_config.setdefault(SECTION, {}).update(cfg)
        await _save(self._bot, guild.id, full_config)

        embed = await build_panel(guild, self._bot, full_config)
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        await interaction.edit_original_response(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Botao de toggle especifico
# ---------------------------------------------------------------------------


class _BtnToggle(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, enabled: bool) -> None:
        super().__init__(
            label="Desativar" if enabled else "Ativar",
            style=discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success,
            row=0,
        )
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                "Apenas o dono desta sessao pode interagir.", ephemeral=True
            )
            return

        await interaction.response.defer()

        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        section_cfg = full_config.setdefault(SECTION, {})
        section_cfg["enabled"] = not bool(section_cfg.get("enabled", False))
        await _save(self._bot, guild.id, full_config)

        embed = await build_panel(guild, self._bot, full_config)
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        await interaction.edit_original_response(embed=embed, view=view)


class _BtnConfigurarCanal(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Configurar Canal", style=discord.ButtonStyle.secondary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                "Apenas o dono desta sessao pode interagir.", ephemeral=True
            )
            return
        await interaction.response.send_modal(
            CanalModal(self._bot, self._owner_id, self._module_slug, self._cfg)
        )


class _BtnReset(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                "Apenas o dono desta sessao pode interagir.", ephemeral=True
            )
            return

        await interaction.response.defer()

        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        full_config[SECTION] = dict(DEFAULTS)
        await _save(self._bot, guild.id, full_config)

        embed = await build_panel(guild, self._bot, full_config)
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        await interaction.edit_original_response(embed=embed, view=view)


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
        self._setup_items()

    def _setup_items(self) -> None:
        module_slug = self.module_slug

        # Mantem apenas BackToModuleButton e HomeButton do pai (SectionConfigView)
        to_keep = []
        for item in self.children:
            cls_name = type(item).__name__
            if cls_name in ("BackToModuleButton", "HomeButton"):
                to_keep.append(item)

        self.clear_items()

        guild_id = getattr(self.bot, "_last_guild_id", None)
        cfg: dict = dict(DEFAULTS)
        if guild_id:
            full = self.bot.get_guild_config(guild_id)
            cfg = {**DEFAULTS, **full.get(SECTION, {})}

        enabled = cfg.get("enabled", False)

        # Row 0 — Voltar, Ativar/Desativar, Configurar Canal, Resetar (segue o print 1)
        for item in to_keep:
            if type(item).__name__ == "BackToModuleButton":
                self.add_item(item)

        self.add_item(_BtnToggle(self.bot, self.owner_id, module_slug, enabled))
        self.add_item(_BtnConfigurarCanal(self.bot, self.owner_id, module_slug, cfg))
        self.add_item(_BtnReset(self.bot, self.owner_id, module_slug))

        for item in to_keep:
            if type(item).__name__ == "HomeButton":
                self.add_item(item)


# ---------------------------------------------------------------------------
# Embed da sugestao (segue o print 2)
# ---------------------------------------------------------------------------

def _build_suggestion_embed(
    author: discord.Member | discord.User,
    text: str,
    created_at: discord.utils.utcnow,
    positive: int,
    negative: int,
) -> discord.Embed:
    # Timestamp dinamico: o proprio Discord atualiza "ha X segundos/minutos" em tempo real
    timestamp_str = f"<t:{int(created_at.timestamp())}:R>"
    footer_time_str = f"<t:{int(created_at.timestamp())}:t>"

    # Cor preta (0x000000) conforme ajustado
    embed = discord.Embed(color=0x000000)

    embed.set_author(
        name=str(author),
        icon_url=author.display_avatar.url if author.display_avatar else None,
    )

    # Mantem a foto do autor na direita como miniatura
    embed.set_thumbnail(url=author.display_avatar.url if author.display_avatar else None)

    # Emoji custom de usuarios, ID sem crases
    embed.add_field(
        name="<:a_button_users:1521565099083431997> Usuario(a)",
        value=f"{author.mention} ({author.id})",
        inline=False,
    )

    # Campo de sugestao com o bloco de codigo mantido
    embed.add_field(
        name="<:rules_book_discord:1521563813185323208> Sugestao",
        value=f"```{text}```",
        inline=False,
    )

    # Campo da data com o emoji custom
    embed.add_field(
        name="<:clock:1521565051188940952> Data",
        value=timestamp_str,
        inline=False,
    )

    # Rodape com a string de tempo dinamica
    embed.set_footer(
        text=f"Vote abaixo • Hoje as {footer_time_str}",
        icon_url=author.display_avatar.url if author.display_avatar else None,
    )

    return embed


# ---------------------------------------------------------------------------
# View de votacao (botoes da sugestao)
# ---------------------------------------------------------------------------


class SuggestionView(discord.ui.View):
    def __init__(self, message_id: int) -> None:
        super().__init__(timeout=None)
        self.message_id = message_id
        self._update_labels()

    def _update_labels(self) -> None:
        data = _SUGGESTIONS.get(self.message_id)
        if not data:
            return
        pos = len(data["positive"])
        neg = len(data["negative"])
        total = pos + neg
        pos_pct = round((pos / total) * 100, 1) if total else 0.0
        neg_pct = round((neg / total) * 100, 1) if total else 0.0

        self.btn_positive.label = f"({pos_pct}%)"
        self.btn_negative.label = f"({neg_pct}%)"

    @discord.ui.button(
        label="(0.0%)",
        style=discord.ButtonStyle.success,
        emoji="<a:38899greenloading:1513667812088873073>",
        custom_id="suggestion_positive",
    )
    async def btn_positive(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._vote(interaction, positive=True)

    @discord.ui.button(
        label="(0.0%)",
        style=discord.ButtonStyle.danger,
        emoji="<a:31830redloading:1513667612230418494>",
        custom_id="suggestion_negative",
    )
    async def btn_negative(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._vote(interaction, positive=False)

    @discord.ui.button(
        label="",
        style=discord.ButtonStyle.secondary,
        emoji="<:info2:1521566532050616450>",
        custom_id="suggestion_stats",
    )
    async def btn_stats(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._show_stats(interaction)

    async def _vote(self, interaction: discord.Interaction, positive: bool) -> None:
        if interaction.user.bot:
            await interaction.response.send_message("Bots nao podem votar.", ephemeral=True)
            return

        data = _SUGGESTIONS.get(self.message_id)
        if data is None:
            await interaction.response.send_message(
                "Esta sugestao nao esta mais disponivel para votacao.", ephemeral=True
            )
            return

        user_id = interaction.user.id
        positives: set[int] = data["positive"]
        negatives: set[int] = data["negative"]

        if positive:
            if user_id in positives:
                positives.discard(user_id)
            else:
                positives.add(user_id)
                negatives.discard(user_id)
        else:
            if user_id in negatives:
                negatives.discard(user_id)
            else:
                negatives.add(user_id)
                positives.discard(user_id)

        await interaction.response.defer()
        await self._refresh_embed(interaction)

    async def _refresh_embed(self, interaction: discord.Interaction) -> None:
        data = _SUGGESTIONS.get(self.message_id)
        if data is None:
            return

        guild = interaction.guild
        author = guild.get_member(data["author_id"]) or await interaction.client.fetch_user(data["author_id"])

        embed = _build_suggestion_embed(
            author,
            data["text"],
            data["created_at"],
            len(data["positive"]),
            len(data["negative"]),
        )

        self._update_labels()

        try:
            await interaction.message.edit(embed=embed, view=self)
        except discord.HTTPException:
            pass

    async def _show_stats(self, interaction: discord.Interaction) -> None:
        data = _SUGGESTIONS.get(self.message_id)
        if data is None:
            await interaction.response.send_message(
                "Esta sugestao nao esta mais disponivel.", ephemeral=True
            )
            return

        is_author = interaction.user.id == data["author_id"]
        is_admin = interaction.user.guild_permissions.administrator
        is_manage_guild = interaction.user.guild_permissions.manage_guild

        if not (is_author or is_admin or is_manage_guild):
            await interaction.response.send_message(
                "Voce nao possui permissao para visualizar as estatisticas desta sugestao.",
                ephemeral=True,
            )
            return

        guild = interaction.guild

        async def _names(ids: set[int]) -> str:
            if not ids:
                return "Ninguem votou"
            names = []
            for uid in ids:
                member = guild.get_member(uid)
                names.append(member.mention if member else f"<@{uid}>")
            return "\n".join(names)

        positive_names = await _names(data["positive"])
        negative_names = await _names(data["negative"])
        total = len(data["positive"]) + len(data["negative"])
        percent = _calc_percent(len(data["positive"]), len(data["negative"]))

        author_member = guild.get_member(data["author_id"])
        author_mention = author_member.mention if author_member else f"<@{data['author_id']}>"

        stats_embed = discord.Embed(
            title="📊 Estatisticas da Sugestao",
            color=0xFFFFFF,
        )
        stats_embed.add_field(name="Autor", value=author_mention, inline=False)
        stats_embed.add_field(
            name="Usuarios que votaram Positivo:",
            value=positive_names,
            inline=False,
        )
        stats_embed.add_field(
            name="Usuarios que votaram Negativo:",
            value=negative_names,
            inline=False,
        )
        stats_embed.add_field(name="Total de Votos", value=str(total), inline=True)
        stats_embed.add_field(name="Aprovacao", value=f"{percent}%", inline=True)
        stats_embed.add_field(name="Reprovacao", value=f"{round(100 - percent, 1)}%", inline=True)
        stats_embed.set_footer(text=f"Solicitado por {interaction.user.display_name}")

        await interaction.response.send_message(embed=stats_embed, ephemeral=True)


# ---------------------------------------------------------------------------
# Cog de eventos
# ---------------------------------------------------------------------------


class SuggestionCog(commands.Cog):
    """Escuta mensagens no canal configurado e transforma em sugestoes automaticas."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        full_config = self.bot.get_guild_config(message.guild.id)
        cfg: dict = {**DEFAULTS, **full_config.get(SECTION, {})}

        if not cfg.get("enabled", False):
            return

        channel_id = cfg.get("channel_id")
        if not channel_id or message.channel.id != channel_id:
            return

        # Verifica se possui apenas texto
        has_extra = bool(
            message.attachments
            or message.embeds
            or message.stickers
            or message.poll
        )

        if has_extra or not message.content.strip():
            try:
                await message.delete()
            except discord.HTTPException:
                pass

            try:
                await message.channel.send(
                    f"{message.author.mention} Somente mensagens de texto podem ser utilizadas como sugestao.",
                    delete_after=6,
                )
            except discord.HTTPException:
                pass
            return

        text = message.content.strip()

        try:
            await message.delete()
        except discord.HTTPException:
            pass

        created_at = discord.utils.utcnow()
        embed = _build_suggestion_embed(message.author, text, created_at, 0, 0)

        try:
            sent = await message.channel.send(embed=embed)
        except discord.HTTPException:
            return

        view = SuggestionView(sent.id)
        try:
            await sent.edit(view=view)
        except discord.HTTPException:
            pass

        thread_id: int | None = None
        try:
            thread = await sent.create_thread(
                name=f"💬 Discussao • {message.author.display_name}",
                auto_archive_duration=1440,
            )
            thread_id = thread.id

            thread_embed = discord.Embed(
                description=(
                    "Este topico foi criado automaticamente para discutir esta sugestao.\n"
                    "Utilize este espaco para argumentar, apresentar ideias ou complementar a proposta."
                ),
                color=0xFFFFFF,
            )
            await thread.send(embed=thread_embed)
        except discord.HTTPException:
            pass

        _SUGGESTIONS[sent.id] = {
            "guild_id": message.guild.id,
            "channel_id": message.channel.id,
            "message_id": sent.id,
            "thread_id": thread_id,
            "author_id": message.author.id,
            "text": text,
            "created_at": created_at,
            "positive": set(),
            "negative": set(),
            "status": "Em votacao",
        }

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        data = _SUGGESTIONS.pop(message.id, None)
        if not data:
            return

        thread_id = data.get("thread_id")
        if not thread_id or message.guild is None:
            return

        thread = message.guild.get_thread(thread_id)
        if thread is not None:
            try:
                await thread.delete()
            except discord.HTTPException:
                pass


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SuggestionCog(bot))