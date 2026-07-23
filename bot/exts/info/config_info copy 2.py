from __future__ import annotations

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView

# ---------------------------------------------------------------------------
# Metadados do modulo
# ---------------------------------------------------------------------------

MENU_INFO = {"name": "Booster", "description": "Sistema de Booster"}

SECTION = "booster"
TITLE = "Sistema de Booster"
DESCRIPTION = "Configure cargos, canal de log e mensagem para boosters do servidor."

DEFAULTS: dict = {
    "role_ids": [],
    "log_channel_id": None,
    "boost_channel_id": None,
    "message": "Nao foi definida.",
}

# ---------------------------------------------------------------------------
# Helpers de exibicao
# ---------------------------------------------------------------------------


def _fmt_channel(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "Nenhum"
    ch = guild.get_channel(channel_id)
    return ch.mention if ch else "Canal removido"


def _fmt_roles(guild: discord.Guild, role_ids: list[int]) -> str:
    if not role_ids:
        return "Nenhum"
    parts: list[str] = []
    for rid in role_ids:
        role = guild.get_role(rid)
        parts.append(role.mention if role else f"<cargo {rid}>")
    return ", ".join(parts)


async def _save(bot, guild_id: int, full_config: dict) -> None:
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


# ---------------------------------------------------------------------------
# build_panel — unica fonte de verdade do embed principal
# ---------------------------------------------------------------------------


async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = {**DEFAULTS, **config.get(SECTION, {})}
    enabled = config.get(SECTION, {}).get("enabled", False)

    embed = discord.Embed(
        title=TITLE,
        description=DESCRIPTION,
        color=0xFFFFFF,
    )
    embed.add_field(
        name="Status",
        value="<a:38899greenloading:1513667812088873073> Ativo" if enabled else "<a:31830redloading:1513667612230418494> Inativo",
        inline=False,
    )
    embed.add_field(
        name="Configuracoes",
        value=(
            f"**Cargos dos Boosters:** {_fmt_roles(guild, cfg['role_ids'])}\n"
            f"**Canal de Logs:** {_fmt_channel(guild, cfg['log_channel_id'])}\n"
            f"**Canal de Boost:** {_fmt_channel(guild, cfg['boost_channel_id'])}\n"
            f"**Mensagem:**\n```\n{cfg['message']}\n```"
        ),
        inline=False,
    )
    embed.add_field(
        name="Observacoes",
        value=(
            "E fundamental definir o canal de logs para que o sistema funcione corretamente.\n"
            "Use `{member}` para mencionar o usuario, `{username}` para o nome e `{server}` para o servidor."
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
# Modais
# ---------------------------------------------------------------------------


class CanaisModal(discord.ui.Modal, title="Configurar Canais"):
    log_channel = discord.ui.TextInput(
        label="Canal de Logs (ID ou #nome)",
        placeholder="Ex: 123456789012345678 ou deixe vazio para remover",
        required=False,
        max_length=30,
    )
    boost_channel = discord.ui.TextInput(
        label="Canal de Boost (ID ou #nome)",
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

        if current_cfg.get("log_channel_id"):
            self.log_channel.default = str(current_cfg["log_channel_id"])
        if current_cfg.get("boost_channel_id"):
            self.boost_channel.default = str(current_cfg["boost_channel_id"])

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
        cfg["log_channel_id"] = self._resolve_channel(guild, self.log_channel.value)
        cfg["boost_channel_id"] = self._resolve_channel(guild, self.boost_channel.value)

        full_config = self._bot.get_guild_config(guild.id)
        full_config.setdefault(SECTION, {}).update(cfg)
        await _save(self._bot, guild.id, full_config)

        embed = await build_panel(guild, self._bot, full_config)
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        await interaction.edit_original_response(embed=embed, view=view)


class MensagemModal(discord.ui.Modal, title="Configurar Mensagem de Boost"):
    mensagem = discord.ui.TextInput(
        label="Mensagem",
        style=discord.TextStyle.paragraph,
        placeholder="Use {member} para mencionar, {username} para o nome, {server} para o servidor",
        required=True,
        max_length=1024,
    )

    def __init__(self, bot, owner_id: int, module_slug: str, current_cfg: dict) -> None:
        super().__init__()
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._current_cfg = current_cfg
        msg = current_cfg.get("message", "")
        if msg and msg != "Nao foi definida.":
            self.mensagem.default = msg

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        cfg = dict(self._current_cfg)
        cfg["message"] = self.mensagem.value.strip() or "Nao foi definida."

        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        full_config.setdefault(SECTION, {}).update(cfg)
        await _save(self._bot, guild.id, full_config)

        embed = await build_panel(guild, self._bot, full_config)
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        await interaction.edit_original_response(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Botao de toggle especifico do booster (substitui o generico do panels.py)
# ---------------------------------------------------------------------------


class _BtnToggle(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, enabled: bool) -> None:
        super().__init__(
            label="Ativar" if not enabled else "Desativar",
            style=discord.ButtonStyle.success if not enabled else discord.ButtonStyle.danger,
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


# ---------------------------------------------------------------------------
# Botao de reset especifico do booster
# ---------------------------------------------------------------------------


class _BtnReset(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Resetar", style=discord.ButtonStyle.danger, row=0)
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
# ConfigView principal — NAO herda botoes genericos do SectionConfigView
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
        # Limpa os botoes genericos adicionados pelo SectionConfigView pai
        # (ToggleEnabledButton e ResetButton genericos) mantendo apenas
        # BackToModuleButton e HomeButton
        to_keep = []
        for item in self.children:
            cls_name = type(item).__name__
            if cls_name in ("BackToModuleButton", "HomeButton"):
                to_keep.append(item)

        self.clear_items()
        for item in to_keep:
            self.add_item(item)

        guild_id = getattr(self.bot, "_last_guild_id", None)
        cfg: dict = dict(DEFAULTS)
        if guild_id:
            full = self.bot.get_guild_config(guild_id)
            cfg = {**DEFAULTS, **full.get(SECTION, {})}

        enabled = cfg.get("enabled", False)

        # Row 0 — toggle, reset, voltar, inicio
        self.add_item(_BtnToggle(self.bot, self.owner_id, module_slug, enabled))
        self.add_item(_BtnReset(self.bot, self.owner_id, module_slug))

        # Row 1 — acoes de configuracao
        self.add_item(_BtnConfigurarMensagem(self.bot, self.owner_id, module_slug, cfg))
        self.add_item(_BtnAdicionarCanal(self.bot, self.owner_id, module_slug, cfg))
        self.add_item(_BtnAdicionarCargo(self.bot, self.owner_id, module_slug, cfg))

    # _setup_items precisa do module_slug como variavel local; corrige referencia
    def _setup_items(self) -> None:
        module_slug = self.module_slug

        to_keep = []
        for item in self.children:
            cls_name = type(item).__name__
            if cls_name in ("BackToModuleButton", "HomeButton"):
                to_keep.append(item)

        self.clear_items()
        for item in to_keep:
            self.add_item(item)

        guild_id = getattr(self.bot, "_last_guild_id", None)
        cfg: dict = dict(DEFAULTS)
        if guild_id:
            full = self.bot.get_guild_config(guild_id)
            cfg = {**DEFAULTS, **full.get(SECTION, {})}

        enabled = cfg.get("enabled", False)

        self.add_item(_BtnToggle(self.bot, self.owner_id, module_slug, enabled))
        self.add_item(_BtnReset(self.bot, self.owner_id, module_slug))
        self.add_item(_BtnConfigurarMensagem(self.bot, self.owner_id, module_slug, cfg))
        self.add_item(_BtnAdicionarCanal(self.bot, self.owner_id, module_slug, cfg))
        self.add_item(_BtnAdicionarCargo(self.bot, self.owner_id, module_slug, cfg))


# ---------------------------------------------------------------------------
# Classe base dos botoes de configuracao
# ---------------------------------------------------------------------------


class _OwnerButton(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict, **kwargs) -> None:
        super().__init__(**kwargs)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._cfg = cfg

    async def _check_owner(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                "Apenas o dono desta sessao pode interagir.", ephemeral=True
            )
            return False
        return True

    async def _refresh(self, interaction: discord.Interaction, new_cfg: dict) -> None:
        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        full_config.setdefault(SECTION, {}).update(new_cfg)
        await _save(self._bot, guild.id, full_config)

        embed = await build_panel(guild, self._bot, full_config)
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        await interaction.edit_original_response(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Botoes de configuracao
# ---------------------------------------------------------------------------


class _BtnConfigurarMensagem(_OwnerButton):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(
            bot, owner_id, module_slug, cfg,
            label="Configurar Mensagem",
            style=discord.ButtonStyle.secondary,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        await interaction.response.send_modal(
            MensagemModal(self._bot, self._owner_id, self._module_slug, self._cfg)
        )


class _BtnAdicionarCanal(_OwnerButton):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(
            bot, owner_id, module_slug, cfg,
            label="Configurar Canais",
            style=discord.ButtonStyle.secondary,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        await interaction.response.send_modal(
            CanaisModal(self._bot, self._owner_id, self._module_slug, self._cfg)
        )


class _BtnAdicionarCargo(_OwnerButton):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(
            bot, owner_id, module_slug, cfg,
            label="Gerenciar Cargos",
            style=discord.ButtonStyle.secondary,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return

        await interaction.response.defer()

        guild = interaction.guild
        channel = interaction.channel

        prompt_embed = discord.Embed(
            title="Gerenciar Cargos de Booster",
            description=(
                "Para adicionar: mencione o cargo  ->  @Booster\n"
                "Para remover: use `remover` antes do cargo  ->  `remover @Booster`\n\n"
                "Voce pode mencionar multiplos cargos ao mesmo tempo.\n"
                "Digite `cancelar` para sair."
            ),
            color=0xFFFFFF,
        )
        prompt_msg = await channel.send(embed=prompt_embed)

        def check(m: discord.Message) -> bool:
            return m.author.id == self._owner_id and m.channel.id == channel.id

        msg: discord.Message | None = None
        try:
            msg = await self._bot.wait_for("message", check=check, timeout=60.0)
        except Exception:
            pass
        finally:
            try:
                await prompt_msg.delete()
            except Exception:
                pass

        if msg is None:
            return

        try:
            await msg.delete()
        except Exception:
            pass

        content = msg.content.strip()
        if content.lower() == "cancelar":
            return

        cfg = dict(self._cfg)
        role_ids: list[int] = list(cfg.get("role_ids", []))
        removing = content.lower().startswith("remover")
        mentioned_ids = [r.id for r in msg.role_mentions]

        if not mentioned_ids:
            err = discord.Embed(
                description="Nenhum cargo mencionado. Mencione ao menos um cargo.",
                color=0xFFFFFF,
            )
            await channel.send(embed=err, delete_after=5)
            return

        if removing:
            removed = [rid for rid in mentioned_ids if rid in role_ids]
            for rid in removed:
                role_ids.remove(rid)
            cfg["role_ids"] = role_ids
            if not removed:
                err = discord.Embed(
                    description="Nenhum dos cargos mencionados estava na lista.",
                    color=0xFFFFFF,
                )
                await channel.send(embed=err, delete_after=5)
        else:
            added = [rid for rid in mentioned_ids if rid not in role_ids]
            role_ids.extend(added)
            cfg["role_ids"] = role_ids

        await self._refresh(interaction, cfg)


# ---------------------------------------------------------------------------
# Helpers de log
# ---------------------------------------------------------------------------


async def _send_log(
    bot,
    guild: discord.Guild,
    member: discord.Member,
    action: str,  # "boosted" | "unboosted"
    log_channel_id: int | None,
) -> None:
    if not log_channel_id:
        return
    log_ch = guild.get_channel(log_channel_id)
    if not isinstance(log_ch, discord.TextChannel):
        return

    now_ts = discord.utils.utcnow()
    timestamp_str = f"<t:{int(now_ts.timestamp())}:F>"

    if action == "boosted":
        title = "🌟 LOG DE IMPULSO"
        action_line = "Novo boost recebido!"
        extra = ""
    else:
        title = "💔 LOG DE IMPULSO ALTERADO"
        action_line = "Boost removido."
        extra = (
            "\n**Motivo presumido:** O usuario retirou o boost ou a assinatura do Nitro expirou."
            "\n**Acao necessaria:** Verificar e remover cargos personalizados/vantagens VIP se aplicavel."
        )

    description = (
        f"**Usuario:** {member.mention} (`{member.id}`)\n"
        f"**Acao:** {action_line}"
        f"{extra}\n"
        f"**Data:** {timestamp_str}"
    )

    log_emb = discord.Embed(title=title, description=description, color=0xFFFFFF)
    log_emb.set_thumbnail(url=member.display_avatar.url if member.display_avatar else None)
    log_emb.set_author(
        name=f"{member.display_name} ({member.name})",
        icon_url=member.display_avatar.url if member.display_avatar else None,
    )
    log_emb.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )

    try:
        await log_ch.send(embed=log_emb)
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------------------
# Cog de eventos
# ---------------------------------------------------------------------------


class BoosterCog(commands.Cog):
    """Escuta member_update para detectar novos boosters e executar as acoes configuradas."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        boosted_now = before.premium_since is None and after.premium_since is not None
        unboosted_now = before.premium_since is not None and after.premium_since is None

        if not boosted_now and not unboosted_now:
            return

        guild = after.guild
        full_config = self.bot.get_guild_config(guild.id)
        cfg: dict = {**DEFAULTS, **full_config.get(SECTION, {})}

        if not full_config.get(SECTION, {}).get("enabled", False):
            return

        log_channel_id: int | None = cfg.get("log_channel_id")

        role_ids: list[int] = cfg.get("role_ids", [])
        roles_to_change = [r for rid in role_ids if (r := guild.get_role(rid))]

        if roles_to_change:
            try:
                if boosted_now:
                    await after.add_roles(*roles_to_change, reason="Novo Booster detectado")
                else:
                    await after.remove_roles(*roles_to_change, reason="Booster removido")
            except discord.HTTPException:
                pass

        if unboosted_now:
            await _send_log(self.bot, guild, after, "unboosted", log_channel_id)
            return

        boost_channel_id: int | None = cfg.get("boost_channel_id")
        message_text: str = cfg.get("message", DEFAULTS["message"])

        formatted = (
            message_text
            .replace("{member}", after.mention)
            .replace("{username}", after.display_name)
            .replace("{server}", guild.name)
        )

        if boost_channel_id:
            ch = guild.get_channel(boost_channel_id)
            if isinstance(ch, discord.TextChannel):
                try:
                    await ch.send(formatted)
                except discord.HTTPException:
                    pass

        await _send_log(self.bot, guild, after, "boosted", log_channel_id)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(BoosterCog(bot))