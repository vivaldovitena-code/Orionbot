from __future__ import annotations

import re
from typing import Any, Mapping

import discord
from discord.ext import commands

from bot.bot import OrionBot
from bot.embed import make_embed
from bot.exts.backend.menu import BackToModuleButton, ConfigPanelView, HomeButton

# ─────────────────────────────────────────────
#  Constantes do módulo
# ─────────────────────────────────────────────

MENU_INFO = {"name": "Sistema de Panela", "description": "Configure o sistema de Panela"}
MODULE_SLUG = "panela"
SECTION = "Sistema de Panela"
SECTION_DB = "Panela DB"
TITLE = "Configuração da Panela"
DESCRIPTION = "Configure as opções da panela e seus limites por cargo:"

SLOT_KEYS = ["slot1", "slot2", "slot3"]

SLOT_DEFAULTS: dict[str, Any] = {
    "nome": None,
    "emoji": None,
    "cargo_id": None,
    "limites": {},
}

DEFAULTS: dict[str, Any] = {
    "slot1": dict(SLOT_DEFAULTS, nome="lady"),
    "slot2": dict(SLOT_DEFAULTS, nome="antiban"),
    "slot3": dict(SLOT_DEFAULTS, nome="opcional"),
}

_EMOJI_RE = re.compile(
    r"(<a?:[A-Za-z0-9_]+:\d+>"
    r"|[\U00010000-\U0010FFFF]"
    r"|[\U00002600-\U000027BF]"
    r"|[\U0001F300-\U0001F9FF])"
)
_CUSTOM_EMOJI_RE = re.compile(r"<(a?):([A-Za-z0-9_]+):(\d+)>")


# ─────────────────────────────────────────────
#  Helpers — Config
# ─────────────────────────────────────────────

def get_panela_config(bot: OrionBot, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key in SLOT_KEYS:
        if key not in section:
            section[key] = dict(SLOT_DEFAULTS, nome=DEFAULTS[key]["nome"])
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def get_slot(bot: OrionBot, guild_id: int, slot_key: str) -> dict[str, Any]:
    config = get_panela_config(bot, guild_id)
    slot = config.get(slot_key, {})
    if not isinstance(slot, dict):
        slot = {}
    for k, v in SLOT_DEFAULTS.items():
        slot.setdefault(k, v)
    return slot


def save_slot(bot: OrionBot, guild_id: int, slot_key: str, slot_data: dict[str, Any]) -> None:
    config = get_panela_config(bot, guild_id)
    config[slot_key] = slot_data
    bot.update_guild_config(guild_id, SECTION, config)


def slot_display_name(slot: dict[str, Any]) -> str:
    return slot.get("nome") or "Não definido"


def format_limites(slot: dict[str, Any], guild: discord.Guild) -> str:
    limites: dict = slot.get("limites") or {}
    if not limites:
        return "Nenhum limite configurado"
    lines = []
    for cargo_id, qtd in limites.items():
        role = guild.get_role(int(cargo_id))
        nome_cargo = role.name if role else f"<@&{cargo_id}>"
        lines.append(f"**{nome_cargo}**: {qtd} vaga(s)")
    return "\n".join(lines)


def extrair_emoji(texto: str) -> str | None:
    match = _EMOJI_RE.search(texto)
    return match.group(0) if match else None


def emoji_para_partial(emoji_raw: str | None) -> discord.PartialEmoji | str | None:
    """Converte string de emoji para PartialEmoji (custom) ou str (Unicode)."""
    if not emoji_raw:
        return None
    m = _CUSTOM_EMOJI_RE.match(emoji_raw)
    if m:
        return discord.PartialEmoji(
            animated=m.group(1) == "a",
            name=m.group(2),
            id=int(m.group(3)),
        )
    return emoji_raw


# ─────────────────────────────────────────────
#  Helpers — DB de uso (panela_db)
# ─────────────────────────────────────────────

def get_panela_db(bot: OrionBot, guild_id: int) -> dict[str, Any]:
    db = bot.get_config_section(guild_id, SECTION_DB)
    for key in SLOT_KEYS:
        if key not in db or not isinstance(db[key], list):
            db[key] = []
    return db


def save_panela_db(bot: OrionBot, guild_id: int, db: dict[str, Any]) -> None:
    bot.update_guild_config(guild_id, SECTION_DB, db)


def get_slot_users(bot: OrionBot, guild_id: int, slot_key: str) -> list[int]:
    db = get_panela_db(bot, guild_id)
    return [int(uid) for uid in db.get(slot_key, [])]


def count_slot_used(bot: OrionBot, guild_id: int, slot_key: str) -> int:
    return len(get_slot_users(bot, guild_id, slot_key))


def user_in_slot(bot: OrionBot, guild_id: int, slot_key: str, user_id: int) -> bool:
    return user_id in get_slot_users(bot, guild_id, slot_key)


def add_user_to_slot(bot: OrionBot, guild_id: int, slot_key: str, user_id: int) -> None:
    db = get_panela_db(bot, guild_id)
    users: list = db.get(slot_key, [])
    if user_id not in users:
        users.append(user_id)
    db[slot_key] = users
    save_panela_db(bot, guild_id, db)


def remove_user_from_slot(bot: OrionBot, guild_id: int, slot_key: str, user_id: int) -> None:
    db = get_panela_db(bot, guild_id)
    users: list = db.get(slot_key, [])
    if user_id in users:
        users.remove(user_id)
    db[slot_key] = users
    save_panela_db(bot, guild_id, db)


def reset_slot_users(bot: OrionBot, guild_id: int, slot_key: str) -> list[int]:
    """Remove todos do slot e retorna a lista de user_ids que estavam."""
    db = get_panela_db(bot, guild_id)
    users = [int(uid) for uid in db.get(slot_key, [])]
    db[slot_key] = []
    save_panela_db(bot, guild_id, db)
    return users


def get_limit_for_member(slot: dict[str, Any], member: discord.Member) -> int | None:
    limites: dict = slot.get("limites") or {}
    member_role_ids = {str(r.id) for r in member.roles}
    valores = [v for k, v in limites.items() if k in member_role_ids]
    return max(valores) if valores else None


def get_slots_visiveis(
    bot: OrionBot, guild_id: int, member: discord.Member
) -> list[tuple[str, dict, int, int]]:
    resultado = []
    for key in SLOT_KEYS:
        slot = get_slot(bot, guild_id, key)
        limite = get_limit_for_member(slot, member)
        if limite is not None:
            usadas = count_slot_used(bot, guild_id, key)
            resultado.append((key, slot, usadas, limite))
    return resultado


def membro_pode_usar_panela(bot: OrionBot, guild_id: int, member: discord.Member) -> bool:
    return len(get_slots_visiveis(bot, guild_id, member)) > 0


# ─────────────────────────────────────────────
#  Embeds públicos
# ─────────────────────────────────────────────

def build_panela_publica_embed(
    bot: OrionBot,
    guild: discord.Guild,
    member: discord.Member,
    slots_visiveis: list[tuple[str, dict, int, int]],
) -> discord.Embed:
    embed = make_embed(
        bot,
        guild,
        title=f"Panela de: {member.display_name}",
        description="",
    )
    for _key, slot, usadas, limite in slots_visiveis:
        nome = slot_display_name(slot)
        emoji = slot.get("emoji") or ""
        prefix = f"{emoji} " if emoji else ""
        embed.add_field(
            name=f"{prefix}{nome} {usadas}/{limite}",
            value="\u200b",
            inline=False,
        )
    embed.add_field(
        name="Como usar:",
        value=(
            "> Para limpar determinado cargo, após clicar em um dos botões,\n"
            "> digite **resetar**."
        ),
        inline=False,
    )
    return embed


def build_adicionar_membro_embed(
    bot: OrionBot,
    guild: discord.Guild,
    slot: dict[str, Any],
    usadas: int,
    limite: int,
) -> discord.Embed:
    nome = slot_display_name(slot)
    embed = make_embed(
        bot,
        guild,
        title=f"Adicionar Membro - {nome.capitalize()}",
        description=f"Mencione o usuário que deseja adicionar à opção **{nome.capitalize()}**",
    )
    embed.add_field(
        name="Comandos especiais:",
        value=(
            "- Digite **resetar** para zerar todos os membros\n"
            "- Digite **cancelar** para cancelar a operação"
        ),
        inline=False,
    )
    embed.add_field(
        name="Limite atual:",
        value=f"{usadas}/{limite}",
        inline=False,
    )
    return embed


def build_confirmacao_embed(
    bot: OrionBot,
    guild: discord.Guild,
    target: discord.Member,
    slot: dict[str, Any],
    cargo: discord.Role | None,
) -> discord.Embed:
    nome = slot_display_name(slot)
    cargo_mention = cargo.mention if cargo else "nenhum"
    embed = make_embed(
        bot,
        guild,
        title="Membro adicionado",
        description=(
            f"{target.mention} foi adicionado à opção **{nome.capitalize()}**"
            f" e recebeu o cargo {cargo_mention}!"
        ),
    )
    return embed


def build_erro_embed(bot: OrionBot, guild: discord.Guild, descricao: str) -> discord.Embed:
    return make_embed(bot, guild, title="Erro", description=descricao)


def build_info_embed(bot: OrionBot, guild: discord.Guild, descricao: str) -> discord.Embed:
    return make_embed(bot, guild, title="Informação", description=descricao)


# ─────────────────────────────────────────────
#  Embeds de configuração (admin)
# ─────────────────────────────────────────────

def build_main_embed(bot: OrionBot, guild: discord.Guild) -> discord.Embed:
    embed = make_embed(bot, guild, title=TITLE, description=DESCRIPTION)
    config = get_panela_config(bot, guild.id)
    for key in SLOT_KEYS:
        slot = config.get(key, {})
        if not isinstance(slot, dict):
            slot = {}
        for k, v in SLOT_DEFAULTS.items():
            slot.setdefault(k, v)
        nome = slot.get("nome") or "Não definido"
        limites_texto = format_limites(slot, guild)
        embed.add_field(name=f"**{nome}:**", value=f"Limites por Cargo:\n{limites_texto}", inline=False)
    return embed


def build_slot_embed(bot: OrionBot, guild: discord.Guild, slot_key: str) -> discord.Embed:
    slot = get_slot(bot, guild.id, slot_key)
    nome = slot_display_name(slot)
    cargo_id = slot.get("cargo_id")
    cargo_texto = f"<@&{cargo_id}>" if cargo_id else "Não definido"
    emoji = slot.get("emoji") or "Não definido"
    limites_texto = format_limites(slot, guild)
    embed = make_embed(
        bot,
        guild,
        title=f"Configurando: {nome.upper()}",
        description=f"Configure os detalhes da opção {nome.lower()}:",
    )
    embed.add_field(
        name="Nome do Botão \u2003 Emoji \u2003 Cargo Recebido",
        value=f"{nome} \u2003 {emoji} \u2003 {cargo_texto}",
        inline=False,
    )
    embed.add_field(name="Limites", value=limites_texto, inline=False)
    return embed


# ─────────────────────────────────────────────
#  build_panel (entry point chamado pelo bot)
# ─────────────────────────────────────────────

async def build_panel(guild: discord.Guild, bot: OrionBot, config: Mapping[str, Any]) -> discord.Embed:
    get_panela_config(bot, guild.id)
    return build_main_embed(bot, guild)


# ─────────────────────────────────────────────
#  View pública — !panela
# ─────────────────────────────────────────────

class PanelaPublicaView(discord.ui.View):
    def __init__(
        self,
        bot: OrionBot,
        member: discord.Member,
        slots_visiveis: list[tuple[str, dict, int, int]],
    ) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.member = member
        for slot_key, slot, usadas, limite in slots_visiveis:
            self.add_item(SlotPublicoButton(bot, slot_key, slot, usadas, limite))


class SlotPublicoButton(discord.ui.Button):
    def __init__(
        self,
        bot: OrionBot,
        slot_key: str,
        slot: dict[str, Any],
        usadas: int,
        limite: int,
    ) -> None:
        self.bot = bot
        self.slot_key = slot_key

        nome = slot_display_name(slot)
        label = f"{nome} ({usadas}/{limite})"
        emoji_obj = emoji_para_partial(slot.get("emoji"))

        super().__init__(
            label=label,
            style=discord.ButtonStyle.secondary,
            emoji=emoji_obj,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                embed=build_erro_embed(self.bot, interaction.guild, "Apenas em servidores."),
                ephemeral=True,
            )
            return

        # Apenas o dono da panela pode interagir
        view: PanelaPublicaView = self.view  # type: ignore
        if interaction.user.id != view.member.id:
            await interaction.response.send_message(
                embed=build_erro_embed(
                    self.bot, interaction.guild,
                    "Apenas quem abriu esta panela pode interagir com ela."
                ),
                ephemeral=True,
            )
            return

        member = interaction.user
        guild = interaction.guild
        slot_key = self.slot_key
        slot = get_slot(self.bot, guild.id, slot_key)
        limite = get_limit_for_member(slot, member)

        if limite is None:
            await interaction.response.send_message(
                embed=build_erro_embed(self.bot, guild, "Você não tem permissão para usar este slot."),
                ephemeral=True,
            )
            return

        usadas = count_slot_used(self.bot, guild.id, slot_key)

        # Envia embed de instrução ephemeral e aguarda input no chat
        await interaction.response.send_message(
            embed=build_adicionar_membro_embed(self.bot, guild, slot, usadas, limite),
            ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return (
                m.author.id == member.id
                and m.channel.id == interaction.channel_id
            )

        while True:
            try:
                msg = await self.bot.wait_for("message", check=check, timeout=60.0)
            except TimeoutError:
                await interaction.followup.send(
                    embed=build_info_embed(self.bot, guild, "Tempo esgotado. Operação cancelada."),
                    ephemeral=True,
                )
                return

            texto = msg.content.strip().lower()

            # ── cancelar ──────────────────────────────────
            if texto == "cancelar":
                try:
                    await msg.delete()
                except discord.HTTPException:
                    pass
                await interaction.followup.send(
                    embed=build_info_embed(self.bot, guild, "Operação cancelada."),
                    ephemeral=True,
                )
                return

            # ── resetar ───────────────────────────────────
            if texto == "resetar":
                try:
                    await msg.delete()
                except discord.HTTPException:
                    pass

                user_ids = reset_slot_users(self.bot, guild.id, slot_key)

                # Remove cargo de todos que estavam no slot
                cargo_id = slot.get("cargo_id")
                if cargo_id:
                    role = guild.get_role(int(cargo_id))
                    if role:
                        for uid in user_ids:
                            target = guild.get_member(uid)
                            if target and role in target.roles:
                                try:
                                    await target.remove_roles(role, reason="Panela resetada")
                                except discord.HTTPException:
                                    pass

                await interaction.followup.send(
                    embed=build_info_embed(
                        self.bot, guild,
                        f"Todos os membros foram removidos da opção **{slot_display_name(slot).capitalize()}**."
                    ),
                    ephemeral=True,
                )
                await _atualizar_panela_embed(self.bot, interaction, guild, member)
                return

            # ── mencionar membro ──────────────────────────
            if msg.mentions:
                try:
                    await msg.delete()
                except discord.HTTPException:
                    pass

                target = msg.mentions[0]

                # Verifica se slot ainda tem vagas
                usadas_agora = count_slot_used(self.bot, guild.id, slot_key)
                if usadas_agora >= limite:
                    await interaction.followup.send(
                        embed=build_erro_embed(
                            self.bot, guild,
                            f"O slot está cheio ({usadas_agora}/{limite}). Não é possível adicionar mais membros."
                        ),
                        ephemeral=True,
                    )
                    return

                # Adiciona ao slot
                add_user_to_slot(self.bot, guild.id, slot_key, target.id)

                # Dá o cargo
                cargo_id = slot.get("cargo_id")
                role: discord.Role | None = None
                if cargo_id:
                    role = guild.get_role(int(cargo_id))
                    if role and role not in target.roles:
                        try:
                            await target.add_roles(role, reason="Adicionado à panela")
                        except discord.HTTPException:
                            pass

                # Confirmação pública (não-ephemeral)
                await interaction.followup.send(
                    embed=build_confirmacao_embed(self.bot, guild, target, slot, role),
                    ephemeral=False,
                )

                await _atualizar_panela_embed(self.bot, interaction, guild, member)
                return

            # ── mensagem inválida — ignora e continua aguardando ──
            try:
                await msg.delete()
            except discord.HTTPException:
                pass
            await interaction.followup.send(
                embed=build_erro_embed(
                    self.bot, guild,
                    "Mensagem inválida. Mencione um membro (`@usuário`), "
                    "digite **resetar** ou **cancelar**."
                ),
                ephemeral=True,
            )


async def _atualizar_panela_embed(
    bot: OrionBot,
    interaction: discord.Interaction,
    guild: discord.Guild,
    member: discord.Member,
) -> None:
    slots_visiveis = get_slots_visiveis(bot, guild.id, member)
    embed = build_panela_publica_embed(bot, guild, member, slots_visiveis)
    view = PanelaPublicaView(bot, member, slots_visiveis)
    await interaction.message.edit(embed=embed, view=view)


# ─────────────────────────────────────────────
#  Cog — comando !panela
# ─────────────────────────────────────────────

class PanelaCog(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.command(name="panela")
    @commands.guild_only()
    async def panela(self, ctx: commands.Context) -> None:
        member = ctx.author
        guild = ctx.guild

        try:
            await ctx.message.delete()
        except discord.HTTPException:
            pass

        if not membro_pode_usar_panela(self.bot, guild.id, member):
            await ctx.send(
                embed=build_erro_embed(
                    self.bot, guild,
                    "Você não tem nenhum cargo com acesso à panela."
                ),
                delete_after=8,
            )
            return

        slots_visiveis = get_slots_visiveis(self.bot, guild.id, member)
        embed = build_panela_publica_embed(self.bot, guild, member, slots_visiveis)
        view = PanelaPublicaView(self.bot, member, slots_visiveis)
        await ctx.send(embed=embed, view=view)


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(PanelaCog(bot))


# ─────────────────────────────────────────────
#  Views de configuração (admin)
# ─────────────────────────────────────────────

class SlotConfigView(ConfigPanelView):
    def __init__(self, bot: OrionBot, owner_id: int, slot_key: str) -> None:
        super().__init__(bot, owner_id, MODULE_SLUG)
        self.slot_key = slot_key
        self.add_item(VoltarParaPrincipalButton(row=0))
        self.add_item(DefinirNomeButton(slot_key, row=0))
        self.add_item(DefinirEmojiButton(slot_key, row=0))
        self.add_item(DefinirCargoButton(slot_key, row=0))
        self.add_item(AdicionarLimiteButton(slot_key, row=0))
        self.add_item(GerenciarLimitesButton(slot_key, row=1))


class PanelaConfigView(ConfigPanelView):
    def __init__(self, bot: OrionBot, owner_id: int) -> None:
        super().__init__(bot, owner_id, MODULE_SLUG)
        self.add_item(ConfigurarSlotButton("slot1", row=0))
        self.add_item(ConfigurarSlotButton("slot2", row=0))
        self.add_item(ConfigurarSlotButton("slot3", row=0))
        self.add_item(RemoverUsuariosButton(row=0))
        self.add_item(ResetarTudoButton(row=0))
        self.add_item(ResetarEspecificoButton(row=1))
        back_btn = BackToModuleButton(MODULE_SLUG)
        back_btn.row = 1
        self.add_item(back_btn)
        home_btn = HomeButton()
        home_btn.row = 1
        self.add_item(home_btn)


# ─────────────────────────────────────────────
#  Botões — View Principal (config)
# ─────────────────────────────────────────────

class ConfigurarSlotButton(discord.ui.Button):
    def __init__(self, slot_key: str, row: int = 0) -> None:
        self.slot_key = slot_key
        super().__init__(label="A carregar...", style=discord.ButtonStyle.secondary, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PanelaConfigView = self.view  # type: ignore
        if interaction.guild is None:
            await interaction.response.send_message(
                embed=build_erro_embed(view.bot, interaction.guild, "Apenas em servidores."),
                ephemeral=True,
            )
            return
        embed = build_slot_embed(view.bot, interaction.guild, self.slot_key)
        slot_view = SlotConfigView(view.bot, view.owner_id, self.slot_key)
        await interaction.response.edit_message(embed=embed, view=slot_view)


class RemoverUsuariosButton(discord.ui.Button):
    def __init__(self, row: int = 0) -> None:
        super().__init__(label="Remover Usuários", style=discord.ButtonStyle.danger, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            embed=build_info_embed(
                self.view.bot, interaction.guild,  # type: ignore
                "Funcionalidade de remover usuários será implementada em breve."
            ),
            ephemeral=True,
        )


class ResetarTudoButton(discord.ui.Button):
    def __init__(self, row: int = 0) -> None:
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PanelaConfigView = self.view  # type: ignore
        if interaction.guild is None:
            return
        view.bot.update_guild_config(interaction.guild.id, SECTION, {
            "slot1": dict(SLOT_DEFAULTS, nome="lady"),
            "slot2": dict(SLOT_DEFAULTS, nome="antiban"),
            "slot3": dict(SLOT_DEFAULTS, nome="opcional"),
        })
        embed = build_main_embed(view.bot, interaction.guild)
        new_view = PanelaConfigView(view.bot, view.owner_id)
        _refresh_slot_labels(new_view, view.bot, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=new_view)


class ResetarEspecificoButton(discord.ui.Button):
    def __init__(self, row: int = 1) -> None:
        super().__init__(label="Resetar Específico", style=discord.ButtonStyle.danger, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PanelaConfigView = self.view  # type: ignore
        if interaction.guild is None:
            return
        escolha_view = EscolherSlotResetView(view.bot, view.owner_id, interaction.guild)
        await interaction.response.edit_message(
            embed=make_embed(view.bot, interaction.guild, title="Resetar Específico", description="Escolha qual slot deseja resetar:"),
            view=escolha_view,
        )


# ─────────────────────────────────────────────
#  Botões — View do Slot (config)
# ─────────────────────────────────────────────

class VoltarParaPrincipalButton(discord.ui.Button):
    def __init__(self, row: int = 0) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SlotConfigView = self.view  # type: ignore
        if interaction.guild is None:
            return
        embed = build_main_embed(view.bot, interaction.guild)
        new_view = PanelaConfigView(view.bot, view.owner_id)
        _refresh_slot_labels(new_view, view.bot, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=new_view)


class DefinirNomeButton(discord.ui.Button):
    def __init__(self, slot_key: str, row: int = 0) -> None:
        self.slot_key = slot_key
        super().__init__(label="Definir Nome", style=discord.ButtonStyle.secondary, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SlotConfigView = self.view  # type: ignore
        if interaction.guild is None:
            return

        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(
            embed=make_embed(
                view.bot, interaction.guild,
                title="Definir Nome do Botão",
                description="Digite o **nome** que aparecerá no botão.\nExemplo: `Booster`\n\n_Expira em 60 segundos._",
            ),
            ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except TimeoutError:
            await interaction.followup.send(
                embed=build_info_embed(view.bot, interaction.guild, "Tempo esgotado."),
                ephemeral=True,
            )
            return

        nome = msg.content.strip()
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        slot = get_slot(view.bot, interaction.guild.id, self.slot_key)
        slot["nome"] = nome
        save_slot(view.bot, interaction.guild.id, self.slot_key, slot)

        await interaction.followup.send(
            embed=build_info_embed(view.bot, interaction.guild, f"Nome definido como **{nome}**."),
            ephemeral=True,
        )
        await interaction.message.edit(
            embed=build_slot_embed(view.bot, interaction.guild, self.slot_key),
            view=SlotConfigView(view.bot, view.owner_id, self.slot_key),
        )


class DefinirEmojiButton(discord.ui.Button):
    def __init__(self, slot_key: str, row: int = 0) -> None:
        self.slot_key = slot_key
        super().__init__(label="Definir Emoji", style=discord.ButtonStyle.secondary, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SlotConfigView = self.view  # type: ignore
        if interaction.guild is None:
            return

        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(
            embed=make_embed(
                view.bot, interaction.guild,
                title="Definir Emoji",
                description=(
                    "Envie o **emoji** que será exibido no botão.\n"
                    "Funciona com emojis Unicode (🌸) e emojis do servidor (<:nome:id>).\n\n"
                    "_Expira em 60 segundos._"
                ),
            ),
            ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except TimeoutError:
            await interaction.followup.send(
                embed=build_info_embed(view.bot, interaction.guild, "Tempo esgotado."),
                ephemeral=True,
            )
            return

        emoji = extrair_emoji(msg.content)
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        if emoji is None:
            await interaction.followup.send(
                embed=build_erro_embed(
                    view.bot, interaction.guild,
                    "Nenhum emoji válido encontrado. Envie um emoji Unicode ou do servidor."
                ),
                ephemeral=True,
            )
            return

        slot = get_slot(view.bot, interaction.guild.id, self.slot_key)
        slot["emoji"] = emoji
        save_slot(view.bot, interaction.guild.id, self.slot_key, slot)

        await interaction.followup.send(
            embed=build_info_embed(view.bot, interaction.guild, f"Emoji definido como {emoji}."),
            ephemeral=True,
        )
        await interaction.message.edit(
            embed=build_slot_embed(view.bot, interaction.guild, self.slot_key),
            view=SlotConfigView(view.bot, view.owner_id, self.slot_key),
        )


class DefinirCargoButton(discord.ui.Button):
    def __init__(self, slot_key: str, row: int = 0) -> None:
        self.slot_key = slot_key
        super().__init__(label="Definir Cargo", style=discord.ButtonStyle.secondary, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SlotConfigView = self.view  # type: ignore
        if interaction.guild is None:
            return

        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(
            embed=make_embed(
                view.bot, interaction.guild,
                title="Definir Cargo do Slot",
                description="Mencione o **cargo** que será concedido ao entrar neste slot.\nExemplo: `@VIP`\n\n_Expira em 60 segundos._",
            ),
            ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return (
                m.author.id == interaction.user.id
                and m.channel.id == interaction.channel_id
                and len(m.role_mentions) > 0
            )

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except TimeoutError:
            await interaction.followup.send(
                embed=build_info_embed(view.bot, interaction.guild, "Tempo esgotado."),
                ephemeral=True,
            )
            return

        role = msg.role_mentions[0]
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        slot = get_slot(view.bot, interaction.guild.id, self.slot_key)
        slot["cargo_id"] = role.id
        save_slot(view.bot, interaction.guild.id, self.slot_key, slot)

        await interaction.followup.send(
            embed=build_info_embed(view.bot, interaction.guild, f"Cargo **{role.name}** definido para este slot."),
            ephemeral=True,
        )
        await interaction.message.edit(
            embed=build_slot_embed(view.bot, interaction.guild, self.slot_key),
            view=SlotConfigView(view.bot, view.owner_id, self.slot_key),
        )


class AdicionarLimiteButton(discord.ui.Button):
    def __init__(self, slot_key: str, row: int = 0) -> None:
        self.slot_key = slot_key
        super().__init__(label="Adicionar Limite", style=discord.ButtonStyle.success, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SlotConfigView = self.view  # type: ignore
        if interaction.guild is None:
            return

        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(
            embed=make_embed(
                view.bot, interaction.guild,
                title="Adicionar Limite",
                description="Mencione o **cargo** e o **número** de vagas.\nExemplo: `@Membro 5`\n\n_Expira em 60 segundos._",
            ),
            ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return (
                m.author.id == interaction.user.id
                and m.channel.id == interaction.channel_id
                and len(m.role_mentions) > 0
            )

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except TimeoutError:
            await interaction.followup.send(
                embed=build_info_embed(view.bot, interaction.guild, "Tempo esgotado."),
                ephemeral=True,
            )
            return

        role = msg.role_mentions[0]
        parts = msg.content.replace(role.mention, "").strip().split()
        numero = next((int(p) for p in parts if p.isdigit()), None)

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        if numero is None or numero <= 0:
            await interaction.followup.send(
                embed=build_erro_embed(view.bot, interaction.guild, "Número inválido. Use o formato: `@cargo 5`"),
                ephemeral=True,
            )
            return

        slot = get_slot(view.bot, interaction.guild.id, self.slot_key)
        limites: dict = slot.get("limites") or {}
        limites[str(role.id)] = numero
        slot["limites"] = limites
        save_slot(view.bot, interaction.guild.id, self.slot_key, slot)

        await interaction.followup.send(
            embed=build_info_embed(
                view.bot, interaction.guild,
                f"Limite de **{numero}** vaga(s) definido para o cargo **{role.name}**."
            ),
            ephemeral=True,
        )
        await interaction.message.edit(
            embed=build_slot_embed(view.bot, interaction.guild, self.slot_key),
            view=SlotConfigView(view.bot, view.owner_id, self.slot_key),
        )


class GerenciarLimitesButton(discord.ui.Button):
    def __init__(self, slot_key: str, row: int = 1) -> None:
        self.slot_key = slot_key
        super().__init__(label="Gerenciar Limites", style=discord.ButtonStyle.primary, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SlotConfigView = self.view  # type: ignore
        if interaction.guild is None:
            return

        slot = get_slot(view.bot, interaction.guild.id, self.slot_key)
        limites: dict = slot.get("limites") or {}

        if not limites:
            await interaction.response.send_message(
                embed=build_info_embed(view.bot, interaction.guild, "Nenhum limite configurado para este slot."),
                ephemeral=True,
            )
            return

        gerenciar_view = GerenciarLimitesView(view.bot, view.owner_id, self.slot_key, interaction.guild)
        nome = slot_display_name(slot)
        embed = make_embed(
            view.bot, interaction.guild,
            title=f"Gerenciar Limites — {nome.upper()}",
            description="Selecione um limite para remover:",
        )
        for cargo_id, qtd in limites.items():
            role = interaction.guild.get_role(int(cargo_id))
            nome_cargo = role.name if role else f"ID {cargo_id}"
            embed.add_field(name=nome_cargo, value=f"{qtd} vaga(s)", inline=True)

        await interaction.response.edit_message(embed=embed, view=gerenciar_view)


# ─────────────────────────────────────────────
#  View — Gerenciar Limites
# ─────────────────────────────────────────────

class GerenciarLimitesView(ConfigPanelView):
    def __init__(self, bot: OrionBot, owner_id: int, slot_key: str, guild: discord.Guild) -> None:
        super().__init__(bot, owner_id, MODULE_SLUG)
        self.slot_key = slot_key
        slot = get_slot(bot, guild.id, slot_key)
        limites: dict = slot.get("limites") or {}
        for cargo_id, qtd in limites.items():
            role = guild.get_role(int(cargo_id))
            nome_cargo = role.name if role else f"ID {cargo_id}"
            self.add_item(RemoverLimiteButton(slot_key, cargo_id, nome_cargo, qtd))
        self.add_item(VoltarAoSlotButton(slot_key))


class RemoverLimiteButton(discord.ui.Button):
    def __init__(self, slot_key: str, cargo_id: str, nome_cargo: str, qtd: int) -> None:
        self.slot_key = slot_key
        self.cargo_id = cargo_id
        super().__init__(label=f"Remover {nome_cargo} ({qtd})", style=discord.ButtonStyle.danger)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: GerenciarLimitesView = self.view  # type: ignore
        if interaction.guild is None:
            return
        slot = get_slot(view.bot, interaction.guild.id, self.slot_key)
        limites: dict = slot.get("limites") or {}
        limites.pop(self.cargo_id, None)
        slot["limites"] = limites
        save_slot(view.bot, interaction.guild.id, self.slot_key, slot)
        await interaction.response.edit_message(
            embed=build_slot_embed(view.bot, interaction.guild, self.slot_key),
            view=SlotConfigView(view.bot, view.owner_id, self.slot_key),
        )


class VoltarAoSlotButton(discord.ui.Button):
    def __init__(self, slot_key: str) -> None:
        self.slot_key = slot_key
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: GerenciarLimitesView = self.view  # type: ignore
        if interaction.guild is None:
            return
        await interaction.response.edit_message(
            embed=build_slot_embed(view.bot, interaction.guild, self.slot_key),
            view=SlotConfigView(view.bot, view.owner_id, self.slot_key),
        )


# ─────────────────────────────────────────────
#  View — Escolher Slot para Resetar
# ─────────────────────────────────────────────

class EscolherSlotResetView(ConfigPanelView):
    def __init__(self, bot: OrionBot, owner_id: int, guild: discord.Guild) -> None:
        super().__init__(bot, owner_id, MODULE_SLUG)
        for key in SLOT_KEYS:
            slot = get_slot(bot, guild.id, key)
            self.add_item(ResetarSlotEspecificoButton(key, slot_display_name(slot)))
        self.add_item(VoltarParaPrincipalButton())


class ResetarSlotEspecificoButton(discord.ui.Button):
    def __init__(self, slot_key: str, nome: str) -> None:
        self.slot_key = slot_key
        super().__init__(label=f"Resetar {nome}", style=discord.ButtonStyle.danger)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: EscolherSlotResetView = self.view  # type: ignore
        if interaction.guild is None:
            return
        nome_default = DEFAULTS[self.slot_key]["nome"]
        save_slot(view.bot, interaction.guild.id, self.slot_key, dict(SLOT_DEFAULTS, nome=nome_default))
        embed = build_main_embed(view.bot, interaction.guild)
        new_view = PanelaConfigView(view.bot, view.owner_id)
        _refresh_slot_labels(new_view, view.bot, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=new_view)


# ─────────────────────────────────────────────
#  Helper interno
# ─────────────────────────────────────────────

def _refresh_slot_labels(view: PanelaConfigView, bot: OrionBot, guild: discord.Guild) -> None:
    for item in view.children:
        if isinstance(item, ConfigurarSlotButton):
            slot = get_slot(bot, guild.id, item.slot_key)
            item.label = f"Configurar {slot_display_name(slot)}"


# ─────────────────────────────────────────────
#  ConfigView (entry point da UI do módulo)
# ─────────────────────────────────────────────

class ConfigView(PanelaConfigView):
    def __init__(self, bot: OrionBot, owner_id: int, module_slug: str) -> None:
        super().__init__(bot, owner_id)