from __future__ import annotations

# ===========================================================================
# config_restricao_voz.py — Sistema de Restrição de Usuários em Chamadas de Voz
# ===========================================================================

import asyncio
import copy
import logging

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Metadados
# ---------------------------------------------------------------------------

MENU_INFO   = {"name": "Restrição de Voz", "description": "Restrições de usuários em chamadas de voz"}
SECTION     = "restricao_voz"
TITLE       = "Restrições de Usuários"
DESCRIPTION = "Gerencie restrições que impedem dois membros de entrarem no mesmo canal de voz."

DEFAULTS: dict = {
    "enabled":           False,
    "voice_channel_ids": [],
    "allowed_role_ids":  [],
    "log_channel_id":    None,
    "restrictions":      [],
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    sec  = full.setdefault(SECTION, {})
    for k, v in DEFAULTS.items():
        sec.setdefault(k, copy.deepcopy(v))
    return sec


def _save(bot) -> None:
    bot.save_guild_config()


def _fmt_ch(guild: discord.Guild, ch_id: int | None) -> str:
    if not ch_id:
        return "Nao Definido"
    ch = guild.get_channel(ch_id)
    return ch.mention if ch else f"`{ch_id}`"


def _has_perm(member: discord.Member, cfg: dict) -> bool:
    if member.guild_permissions.administrator:
        return True
    allowed = set(cfg.get("allowed_role_ids", []))
    return bool(allowed & {r.id for r in member.roles})


def _find_restriction(cfg: dict, id_a: int, id_b: int) -> int | None:
    for i, r in enumerate(cfg.get("restrictions", [])):
        if {r["member1_id"], r["member2_id"]} == {id_a, id_b}:
            return i
    return None


async def _resolve_member(
    guild: discord.Guild,
    raw: str,
) -> discord.Member | None:
    """
    Resolve uma string (menção, ID ou nome) para discord.Member.
    Tenta cache primeiro, depois fetch HTTP.
    """
    # Remove <@> de menção
    clean = raw.strip().lstrip("<@").rstrip(">").replace("!", "")

    # Tenta por ID
    if clean.isdigit():
        m = guild.get_member(int(clean))
        if m:
            return m
        try:
            return await guild.fetch_member(int(clean))
        except discord.NotFound:
            return None

    # Tenta por nome/display_name (case-insensitive)
    lower = raw.lower()
    for m in guild.members:
        if m.name.lower() == lower or m.display_name.lower() == lower:
            return m

    return None


# ---------------------------------------------------------------------------
# build_panel
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg     = _cfg(bot, guild.id)
    n_vcs   = len(cfg["voice_channel_ids"])
    n_roles = len(cfg["allowed_role_ids"])

    embed = discord.Embed(title=TITLE, description=DESCRIPTION, color=0xFFFFFF)
    embed.add_field(
        name="Informacoes",
        value=(
            f"Canais de Voz: {n_vcs if n_vcs else 'Todos'}\n"
            f"Cargos Permitidos: {n_roles}\n"
            f"Canal de Logs: {_fmt_ch(guild, cfg['log_channel_id'])}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Observacoes:",
        value=(
            "Por favor, configure os canais bloqueados e os cargos permitidos "
            "para utilizar o comando `!resetcall`. Isso garantira que apenas "
            "usuarios autorizados possam acessar essa funcionalidade."
        ),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(
        text=f"{guild.name} \u00a9",
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


# ===========================================================================
# Painel !resetcall — flow via wait_for (sem UserSelect)
# ===========================================================================
#
# Por que wait_for em vez de UserSelect?
# UserSelect retorna discord.User (sem dados de guild) para membros fora do
# cache, e interaction.response.defer() em selects de mensagens públicas tem
# comportamento inconsistente entre versões do discord.py 2.x.
# O padrão wait_for é o usado em todo o OrionBot e não tem esses problemas.
# ===========================================================================

def _build_resetcall_embed(
    guild: discord.Guild,
    requester: discord.Member,
    member1: discord.Member | None,
    member2: discord.Member | None,
    motivo: str,
    estado: str = "",
) -> discord.Embed:
    embed = discord.Embed(
        title=f"Adicionar Restricoes - {guild.name}",
        color=0xFFFFFF,
    )
    if guild.icon:
        embed.set_author(name=guild.name, icon_url=guild.icon.url)
        embed.set_thumbnail(url=guild.icon.url)

    membros_txt = ""
    if member1:
        membros_txt += f"{member1.mention} (`{member1.id}`)\n"
    if member2:
        membros_txt += f"{member2.mention} (`{member2.id}`)\n"
    if not membros_txt:
        membros_txt = "Nenhum membro adicionado"

    embed.add_field(name="Membros:", value=membros_txt.strip(), inline=False)
    embed.add_field(
        name="Informacoes",
        value=(
            f"Usuario: {member1.mention if member1 else 'Nenhum membro selecionado'}\n"
            f"Motivo: {motivo if motivo else 'Nenhum motivo inserido'}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Observacoes",
        value=(
            "Voce deve selecionar dois usuarios que serao impedidos de entrar "
            "no mesmo canal de voz. Apos a selecao, insira o motivo para a "
            "restricao e confirme a operacao."
        ),
        inline=False,
    )
    if estado:
        embed.add_field(name="Status", value=estado, inline=False)

    embed.set_footer(
        text=f"Comando solicitado por {requester.display_name}",
        icon_url=requester.display_avatar.url if requester.display_avatar else None,
    )
    return embed


class _ResetCallView(discord.ui.View):
    """
    Painel de criação de restrição.
    Botões abrem flows de wait_for no canal — sem UserSelect.
    """
    def __init__(
        self,
        bot,
        guild: discord.Guild,
        requester: discord.Member,
        panel_msg: discord.Message | None = None,
    ) -> None:
        super().__init__(timeout=300)
        self._bot        = bot
        self._guild      = guild
        self._requester  = requester
        self._panel_msg  = panel_msg   # preenchido após o send
        self._member1: discord.Member | None = None
        self._member2: discord.Member | None = None
        self._motivo: str = ""
        self._rebuild()

    def _rebuild(self) -> None:
        self.clear_items()
        self.add_item(_BtnAddMembro1(self))
        self.add_item(_BtnAddMembro2(self))
        self.add_item(_BtnAddMotivo(self))
        self.add_item(_BtnConfirmar(self))

    def embed(self, estado: str = "") -> discord.Embed:
        return _build_resetcall_embed(
            self._guild, self._requester,
            self._member1, self._member2,
            self._motivo, estado,
        )

    async def _refresh_panel(self) -> None:
        """Edita a mensagem do painel com o embed atualizado."""
        if self._panel_msg:
            try:
                self._rebuild()
                await self._panel_msg.edit(embed=self.embed(), view=self)
            except discord.HTTPException:
                pass

    def _check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self._requester.id


# ---------------------------------------------------------------------------
# Botão: Adicionar Membro 1
# ---------------------------------------------------------------------------

class _BtnAddMembro1(discord.ui.Button):
    def __init__(self, parent: _ResetCallView) -> None:
        label = (
            f"Membro 1: {parent._member1.display_name}"
            if parent._member1
            else "Adicionar Membro 1"
        )
        super().__init__(
            label=label,
            style=discord.ButtonStyle.primary if parent._member1 else discord.ButtonStyle.secondary,
            row=0,
        )
        self._parent = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self._parent._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=False)
        await _wait_for_member(interaction, self._parent, slot=1)


# ---------------------------------------------------------------------------
# Botão: Adicionar Membro 2
# ---------------------------------------------------------------------------

class _BtnAddMembro2(discord.ui.Button):
    def __init__(self, parent: _ResetCallView) -> None:
        label = (
            f"Membro 2: {parent._member2.display_name}"
            if parent._member2
            else "Adicionar Membro 2"
        )
        super().__init__(
            label=label,
            style=discord.ButtonStyle.primary if parent._member2 else discord.ButtonStyle.secondary,
            row=0,
        )
        self._parent = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self._parent._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=False)
        await _wait_for_member(interaction, self._parent, slot=2)


# ---------------------------------------------------------------------------
# Botão: Adicionar Motivo
# ---------------------------------------------------------------------------

class _BtnAddMotivo(discord.ui.Button):
    def __init__(self, parent: _ResetCallView) -> None:
        super().__init__(label="Adicionar Motivo", style=discord.ButtonStyle.secondary, row=0)
        self._parent = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self._parent._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.send_modal(_MotivoModal(self._parent))


class _MotivoModal(discord.ui.Modal, title="Motivo da Restricao"):
    motivo = discord.ui.TextInput(
        label="Motivo",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=500,
        placeholder="Descreva o motivo da restricao entre estes membros...",
    )

    def __init__(self, parent: _ResetCallView) -> None:
        super().__init__()
        self._parent = parent
        if parent._motivo:
            self.motivo.default = parent._motivo

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self._parent._motivo = self.motivo.value.strip()
        await self._parent._refresh_panel()


# ---------------------------------------------------------------------------
# Botão: Confirmar
# ---------------------------------------------------------------------------

class _BtnConfirmar(discord.ui.Button):
    def __init__(self, parent: _ResetCallView) -> None:
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=1)
        self._parent = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self._parent._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        m1 = self._parent._member1
        m2 = self._parent._member2

        if not m1 or not m2:
            await interaction.response.send_message(
                embed=discord.Embed(
                    description="Selecione os dois membros antes de confirmar.",
                    color=0xFFFFFF,
                ),
                ephemeral=True,
            )
            return

        if m1.id == m2.id:
            await interaction.response.send_message(
                embed=discord.Embed(
                    description="Os dois membros nao podem ser a mesma pessoa.",
                    color=0xFFFFFF,
                ),
                ephemeral=True,
            )
            return

        if not self._parent._motivo:
            await interaction.response.send_message(
                embed=discord.Embed(
                    description="Adicione um motivo antes de confirmar.",
                    color=0xFFFFFF,
                ),
                ephemeral=True,
            )
            return

        await interaction.response.defer()

        cfg = _cfg(self._parent._bot, self._parent._guild.id)

        if _find_restriction(cfg, m1.id, m2.id) is not None:
            await interaction.followup.send(
                embed=discord.Embed(
                    description="Ja existe uma restricao entre estes dois membros.",
                    color=0xFFFFFF,
                ),
                ephemeral=True,
            )
            return

        cfg["restrictions"].append({
            "member1_id": m1.id,
            "member2_id": m2.id,
            "motivo":     self._parent._motivo,
        })
        _save(self._parent._bot)

        confirm = discord.Embed(
            description=(
                f"Restricao criada com sucesso entre {m1.mention} e {m2.mention}.\n"
                f"**Motivo:** {self._parent._motivo}"
            ),
            color=0xFFFFFF,
        )
        if self._parent._panel_msg:
            await self._parent._panel_msg.edit(embed=confirm, view=None)
        else:
            await interaction.edit_original_response(embed=confirm, view=None)


# ---------------------------------------------------------------------------
# Helper wait_for de membro (usado pelos botões Membro 1 e 2)
# ---------------------------------------------------------------------------

async def _wait_for_member(
    interaction: discord.Interaction,
    parent: _ResetCallView,
    slot: int,
) -> None:
    """
    Envia um prompt no canal, espera o usuário mencionar ou digitar o ID
    de um membro, resolve para discord.Member e atualiza o painel.
    """
    channel = interaction.channel
    guild   = interaction.guild

    prompt = await channel.send(
        embed=discord.Embed(
            description=(
                f"**Membro {slot}:** Mencione o membro (`@usuario`) "
                f"ou envie o ID dele.\nDigite `cancelar` para sair."
            ),
            color=0xFFFFFF,
        )
    )

    def check(m: discord.Message) -> bool:
        return (
            m.author.id == parent._requester.id
            and m.channel.id == channel.id
        )

    try:
        msg = await parent._bot.wait_for("message", check=check, timeout=60.0)
    except asyncio.TimeoutError:
        try:
            await prompt.delete()
        except discord.HTTPException:
            pass
        return

    # Limpa mensagens do flow
    for m in (prompt, msg):
        try:
            await m.delete()
        except discord.HTTPException:
            pass

    if msg.content.strip().lower() == "cancelar":
        return

    # Tenta resolver via menção primeiro, depois via texto
    if msg.mentions:
        raw_member = msg.mentions[0]
        # fetch para garantir discord.Member com dados de guild
        try:
            member = await guild.fetch_member(raw_member.id)
        except discord.NotFound:
            member = None
    else:
        member = await _resolve_member(guild, msg.content.strip())

    if member is None:
        err = await channel.send(
            embed=discord.Embed(
                description="Membro nao encontrado. Tente novamente.",
                color=0xFFFFFF,
            )
        )
        await asyncio.sleep(4)
        try:
            await err.delete()
        except discord.HTTPException:
            pass
        return

    if slot == 1:
        parent._member1 = member
    else:
        parent._member2 = member

    await parent._refresh_panel()


# ===========================================================================
# Lista paginada de restrições
# ===========================================================================

_PAGE_SIZE = 3


def _build_list_embed(
    guild: discord.Guild,
    restrictions: list[dict],
    page: int,
) -> discord.Embed:
    total = max(1, (len(restrictions) + _PAGE_SIZE - 1) // _PAGE_SIZE)
    embed = discord.Embed(title="Lista de Restricoes", color=0xFFFFFF)

    if not restrictions:
        embed.description = "Nenhuma restricao configurada."
        embed.set_footer(text="Pagina 1 de 1")
        return embed

    start = page * _PAGE_SIZE
    for i, r in enumerate(restrictions[start : start + _PAGE_SIZE], start=start + 1):
        m1 = guild.get_member(r["member1_id"])
        m2 = guild.get_member(r["member2_id"])
        n1 = m1.mention if m1 else f"`{r['member1_id']}`"
        n2 = m2.mention if m2 else f"`{r['member2_id']}`"
        embed.add_field(
            name=f"Restricao {i}:",
            value=f"Membro 1: {n1}\nMembro 2: {n2}\nMotivo: {r.get('motivo', 'Nao informado')}",
            inline=False,
        )

    embed.set_footer(text=f"Pagina {page + 1} de {total}")
    return embed


class _ListaView(discord.ui.View):
    def __init__(self, bot, guild: discord.Guild, owner_id: int, page: int = 0) -> None:
        super().__init__(timeout=120)
        self._bot      = bot
        self._guild    = guild
        self._owner_id = owner_id
        self._page     = page
        self._rebuild()

    def _restrictions(self) -> list[dict]:
        return _cfg(self._bot, self._guild.id).get("restrictions", [])

    def _total_pages(self) -> int:
        return max(1, (len(self._restrictions()) + _PAGE_SIZE - 1) // _PAGE_SIZE)

    def _rebuild(self) -> None:
        self.clear_items()
        self.add_item(_PrevBtn(self))
        self.add_item(_NextBtn(self))
        self.add_item(_RemoverBtn(self))

    def current_embed(self) -> discord.Embed:
        return _build_list_embed(self._guild, self._restrictions(), self._page)

    def _check(self, i: discord.Interaction) -> bool:
        return i.user.id == self._owner_id

    async def refresh(self, interaction: discord.Interaction) -> None:
        self._rebuild()
        await interaction.edit_original_response(embed=self.current_embed(), view=self)


class _PrevBtn(discord.ui.Button):
    def __init__(self, p: _ListaView) -> None:
        super().__init__(label="Anterior", style=discord.ButtonStyle.secondary, row=0)
        self._p = p

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self._p._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        if self._p._page > 0:
            self._p._page -= 1
        await self._p.refresh(interaction)


class _NextBtn(discord.ui.Button):
    def __init__(self, p: _ListaView) -> None:
        super().__init__(label="Proximo", style=discord.ButtonStyle.secondary, row=0)
        self._p = p

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self._p._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        if self._p._page < self._p._total_pages() - 1:
            self._p._page += 1
        await self._p.refresh(interaction)


class _RemoverBtn(discord.ui.Button):
    def __init__(self, p: _ListaView) -> None:
        super().__init__(label="Remover Restricao", style=discord.ButtonStyle.danger, row=0)
        self._p = p

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self._p._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        start = self._p._page * _PAGE_SIZE
        chunk = self._p._restrictions()[start : start + _PAGE_SIZE]

        if not chunk:
            await interaction.response.send_message(
                embed=discord.Embed(description="Nenhuma restricao nesta pagina.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        options = []
        for i, r in enumerate(chunk):
            abs_i = start + i
            m1    = self._p._guild.get_member(r["member1_id"])
            m2    = self._p._guild.get_member(r["member2_id"])
            n1    = m1.display_name if m1 else str(r["member1_id"])
            n2    = m2.display_name if m2 else str(r["member2_id"])
            options.append(discord.SelectOption(
                label=f"[{abs_i + 1}] {n1} + {n2}",
                value=str(abs_i),
                description=(r.get("motivo", "")[:50] or "Sem motivo"),
            ))

        await interaction.response.send_message(
            embed=discord.Embed(
                description="Selecione a restricao para remover:",
                color=0xFFFFFF,
            ),
            view=_RemoveSelectView(self._p, options),
            ephemeral=True,
        )


class _RemoveSelectView(discord.ui.View):
    def __init__(self, lista: _ListaView, options: list[discord.SelectOption]) -> None:
        super().__init__(timeout=60)
        self.add_item(_RemoveSelect(lista, options))


class _RemoveSelect(discord.ui.Select):
    def __init__(self, lista: _ListaView, options: list[discord.SelectOption]) -> None:
        super().__init__(placeholder="Escolha a restricao para remover...", options=options, row=0)
        self._lista = lista

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        idx          = int(self.values[0])
        cfg          = _cfg(self._lista._bot, self._lista._guild.id)
        restrictions = cfg.get("restrictions", [])

        if 0 <= idx < len(restrictions):
            removed = restrictions.pop(idx)
            _save(self._lista._bot)
            m1 = self._lista._guild.get_member(removed["member1_id"])
            m2 = self._lista._guild.get_member(removed["member2_id"])
            n1 = m1.mention if m1 else f"`{removed['member1_id']}`"
            n2 = m2.mention if m2 else f"`{removed['member2_id']}`"
            result_text = f"Restricao entre {n1} e {n2} removida com sucesso."
        else:
            result_text = "Restricao nao encontrada."

        await interaction.edit_original_response(
            embed=discord.Embed(description=result_text, color=0xFFFFFF),
            view=None,
        )

        # Corrige página e atualiza lista
        if self._lista._page >= self._lista._total_pages():
            self._lista._page = max(0, self._lista._total_pages() - 1)
        await self._lista.refresh(interaction)


# ===========================================================================
# ConfigView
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
        cfg: dict = _cfg(self.bot, guild_id) if guild_id else {}

        # Row 1
        self.add_item(_BtnCanaisVoz(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnCargosPermitidos(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnCanalLogs(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnGerenciarMembros(self.bot, self.owner_id, self.module_slug, cfg))

        # Row 2
        self.add_item(_BtnListarConfiguracoes(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnResetar(self.bot, self.owner_id, self.module_slug))


# ===========================================================================
# Botões da ConfigView
# ===========================================================================

class _BtnCanaisVoz(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Canais de Voz", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=False)
        guild   = interaction.guild
        channel = interaction.channel

        prompt = await channel.send(embed=discord.Embed(
            description=(
                "Mencione os canais de voz para monitorar.\n"
                "- `remover #canal` para remover\n"
                "- `todos` para monitorar todos os canais\n"
                "- `cancelar` para sair"
            ),
            color=0xFFFFFF,
        ))

        def check(m: discord.Message) -> bool:
            return m.author.id == self._owner_id and m.channel.id == channel.id

        try:
            msg = await self._bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await prompt.delete()
            return

        await prompt.delete()
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        content = msg.content.strip().lower()
        cfg     = _cfg(self._bot, guild.id)

        if content == "cancelar":
            return
        elif content == "todos":
            cfg["voice_channel_ids"] = []
        elif content.startswith("remover"):
            for ch in msg.channel_mentions:
                if ch.id in cfg["voice_channel_ids"]:
                    cfg["voice_channel_ids"].remove(ch.id)
        else:
            for ch in msg.channel_mentions:
                if isinstance(ch, discord.VoiceChannel) and ch.id not in cfg["voice_channel_ids"]:
                    cfg["voice_channel_ids"].append(ch.id)

        _save(self._bot)
        await interaction.edit_original_response(
            embed=await build_panel(guild, self._bot, {}),
            view=ConfigView(self._bot, self._owner_id, self._module_slug),
        )


class _BtnCargosPermitidos(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Cargos Permitidos", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=False)
        guild   = interaction.guild
        channel = interaction.channel

        prompt = await channel.send(embed=discord.Embed(
            description=(
                "Mencione o cargo para adicionar.\n"
                "- `remover @cargo` para remover\n"
                "- `cancelar` para sair"
            ),
            color=0xFFFFFF,
        ))

        def check(m: discord.Message) -> bool:
            return m.author.id == self._owner_id and m.channel.id == channel.id

        try:
            msg = await self._bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await prompt.delete()
            return

        await prompt.delete()
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        content = msg.content.strip().lower()
        cfg     = _cfg(self._bot, guild.id)

        if content == "cancelar":
            return
        elif content.startswith("remover"):
            for role in msg.role_mentions:
                if role.id in cfg["allowed_role_ids"]:
                    cfg["allowed_role_ids"].remove(role.id)
        else:
            for role in msg.role_mentions:
                if role.id not in cfg["allowed_role_ids"]:
                    cfg["allowed_role_ids"].append(role.id)

        _save(self._bot)
        await interaction.edit_original_response(
            embed=await build_panel(guild, self._bot, {}),
            view=ConfigView(self._bot, self._owner_id, self._module_slug),
        )


class _BtnCanalLogs(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug; self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.send_modal(
            _CanalLogsModal(self._bot, self._owner_id, self._module_slug, self._cfg)
        )


class _CanalLogsModal(discord.ui.Modal, title="Definir Canal de Logs"):
    canal = discord.ui.TextInput(
        label="ID do Canal de Logs",
        required=False,
        max_length=25,
        placeholder="ID do canal de texto para logs de desconexao",
    )

    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__()
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug
        if cfg.get("log_channel_id"):
            self.canal.default = str(cfg["log_channel_id"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        guild = interaction.guild
        cfg   = _cfg(self._bot, guild.id)
        raw   = self.canal.value.strip()
        if raw:
            try:
                ch = guild.get_channel(int(raw))
                cfg["log_channel_id"] = ch.id if ch else None
            except ValueError:
                cfg["log_channel_id"] = None
        else:
            cfg["log_channel_id"] = None
        _save(self._bot)
        await interaction.edit_original_response(
            embed=await build_panel(guild, self._bot, {}),
            view=ConfigView(self._bot, self._owner_id, self._module_slug),
        )


class _BtnGerenciarMembros(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Gerenciar Membros", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()

        # Edita o painel para o embed do resetcall, depois guarda a msg
        view = _ResetCallView(self._bot, interaction.guild, interaction.user)
        msg  = await interaction.edit_original_response(embed=view.embed(), view=view)
        # Injeta a referência da mensagem para edições posteriores via wait_for
        view._panel_msg = msg


class _BtnListarConfiguracoes(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Listar Configuracoes", style=discord.ButtonStyle.secondary, row=2)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        view = _ListaView(self._bot, interaction.guild, self._owner_id)
        await interaction.edit_original_response(embed=view.current_embed(), view=view)


class _BtnResetar(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=2)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        full = self._bot.get_guild_config(interaction.guild_id)
        full[SECTION] = copy.deepcopy(DEFAULTS)
        _save(self._bot)
        await interaction.edit_original_response(
            embed=await build_panel(interaction.guild, self._bot, {}),
            view=ConfigView(self._bot, self._owner_id, self._module_slug),
        )


# ===========================================================================
# Cog — on_voice_state_update + !resetcall
# ===========================================================================

class RestricaoVozCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        # Só interessa entrada em canal
        if after.channel is None:
            return
        # Ignora mudança de estado sem mover de canal
        if before.channel and before.channel.id == after.channel.id:
            return

        guild = member.guild
        cfg   = _cfg(self.bot, guild.id)

        monitored = cfg.get("voice_channel_ids", [])
        if monitored and after.channel.id not in monitored:
            return

        restrictions = cfg.get("restrictions", [])
        if not restrictions:
            return

        members_in_vc = {m.id for m in after.channel.members if m.id != member.id}

        for r in restrictions:
            pair = {r["member1_id"], r["member2_id"]}
            if member.id not in pair:
                continue

            partner_id = (pair - {member.id}).pop()
            if partner_id not in members_in_vc:
                continue

            # Desconecta quem acabou de entrar
            try:
                await member.move_to(None, reason="Restricao de voz ativa")
            except discord.HTTPException as exc:
                log.warning("[RestricaoVoz] Falha ao desconectar %s: %s", member, exc)
                return

            # Log
            log_ch_id = cfg.get("log_channel_id")
            if log_ch_id:
                log_ch = guild.get_channel(log_ch_id)
                if isinstance(log_ch, discord.TextChannel):
                    partner = guild.get_member(partner_id)
                    embed   = discord.Embed(title="Restricao de Voz Aplicada", color=0xFFFFFF)
                    embed.add_field(
                        name="Detalhes",
                        value=(
                            f"**Membro desconectado:** {member.mention} (`{member.id}`)\n"
                            f"**Membro ja presente:** "
                            f"{partner.mention if partner else f'`{partner_id}`'}\n"
                            f"**Canal:** {after.channel.mention}\n"
                            f"**Motivo:** {r.get('motivo', 'Nao informado')}"
                        ),
                        inline=False,
                    )
                    if guild.icon:
                        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
                    try:
                        await log_ch.send(embed=embed)
                    except discord.HTTPException:
                        pass
            break

    @commands.command(name="resetcall")
    async def resetcall(self, ctx: commands.Context) -> None:
        cfg = _cfg(self.bot, ctx.guild.id)

        if not _has_perm(ctx.author, cfg):
            await ctx.send(
                embed=discord.Embed(
                    description="Voce nao tem permissao para usar este comando.",
                    color=0xFFFFFF,
                ),
                delete_after=8,
            )
            return

        try:
            await ctx.message.delete()
        except discord.HTTPException:
            pass

        view = _ResetCallView(self.bot, ctx.guild, ctx.author)
        msg  = await ctx.send(embed=view.embed(), view=view)
        # Injeta referência para edições via wait_for
        view._panel_msg = msg


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(RestricaoVozCog(bot))