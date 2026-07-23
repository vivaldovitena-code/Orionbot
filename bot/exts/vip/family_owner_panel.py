from __future__ import annotations

"""
VIP Família — Painel do Dono (!vipf)
=====================================

Este módulo é um COMPLEMENTO ao módulo de administração (config_familias.py,
o arquivo que você enviou). Ele usa a MESMA seção de config ("config_familias")
e o MESMO dicionário `families`, então uma família criada pelo painel de admin
já aparece aqui, e vice-versa.

Fluxo esperado (baseado nos prints enviados):
    !vipf            -> só o DONO da família pode usar. Abre o painel principal
                         com: Criar Cargo, Criar Canal, Gerenciar Família, Fechar.
    addvipf @user     -> dono OU representante pode usar, adiciona alguém na família.
    rmvipf @user       -> dono OU representante pode usar, remove alguém da família.

IMPORTANTE (leia antes de plugar em produção):
-----------------------------------------------
No arquivo de admin que você me mandou, `_handle_create_family` já cria o cargo
e os canais (voz/texto) NA HORA. Só que nos seus prints, uma família recém
criada aparece com "Cargo: Nenhum" e "Canal: Nenhum" — ou seja, quem cria
cargo/canal é o DONO, pelo painel `!vipf`, não o admin.

Para bater 100% com os prints, no admin você precisa parar de criar
role/voice/text channel dentro de `_handle_create_family` e só guardar:
    owner_id, category_id, separator_role_id, has_text_channel, name=None
deixando role_id / voice_channel_id / text_channel_id = None até o dono criar
por aqui. Fiz este módulo já preparado pros dois cenários (família já com
cargo/canal, ou família "vazia" aguardando o dono criar), então ele funciona
mesmo se você não mexer no admin — mas só vai bater visualmente igual ao
print se a família nascer "vazia".
"""

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Config compartilhada com o módulo de admin (mesma seção / mesmos dados)
# ---------------------------------------------------------------------------

SECTION = "config_familias"
MAX_REPRESENTATIVES = 5
MEMBERS_PER_PAGE = 10

FAMILY_FIELD_DEFAULTS: dict[str, Any] = {
    "name": None,
    "color": None,          # int, ex: 0xFF0000
    "emoji": None,           # unicode emoji do cargo
    "voice_limit": 0,        # 0 = sem limite
    "representatives": [],   # list[int] (ids)
    "voice_sessions": {},    # {str(user_id): iso_datetime_entrou}
    "voice_total": {},       # {str(user_id): segundos_acumulados}
}


def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    if "families" not in section:
        section["families"] = {}
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _ensure_family_fields(fam: dict[str, Any]) -> bool:
    changed = False
    for key, value in FAMILY_FIELD_DEFAULTS.items():
        if key not in fam:
            fam[key] = value.copy() if isinstance(value, (dict, list)) else value
            changed = True
    return changed


def _find_family_by_owner(cfg: dict[str, Any], user_id: int) -> tuple[str | None, dict[str, Any] | None]:
    for fam_id, fam in cfg.get("families", {}).items():
        if fam.get("owner_id") == user_id:
            return fam_id, fam
    return None, None


def _find_family_by_manager(cfg: dict[str, Any], user_id: int) -> tuple[str | None, dict[str, Any] | None]:
    """Dono OU representante."""
    for fam_id, fam in cfg.get("families", {}).items():
        if fam.get("owner_id") == user_id:
            return fam_id, fam
        if user_id in fam.get("representatives", []):
            return fam_id, fam
    return None, None


def _fmt_duration(total_seconds: int) -> str:
    total_seconds = max(0, int(total_seconds))
    if total_seconds < 60:
        return f"{total_seconds}s"
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    parts = []
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if seconds and not hours:
        parts.append(f"{seconds}s")
    return " ".join(parts) if parts else "0s"


def _voice_seconds_now(fam: dict[str, Any], user_id: int) -> int:
    total = fam.get("voice_total", {}).get(str(user_id), 0)
    session_start = fam.get("voice_sessions", {}).get(str(user_id))
    started = _parse_iso(session_start)
    if started:
        total += int((datetime.now(timezone.utc) - started).total_seconds())
    return int(total)


async def _wait_for_reply(bot: Any, interaction: discord.Interaction) -> discord.Message | None:
    def check(m: discord.Message) -> bool:
        return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

    try:
        msg: discord.Message = await bot.wait_for("message", check=check, timeout=60.0)
    except asyncio.TimeoutError:
        return None
    try:
        await msg.delete()
    except Exception:
        pass
    return msg


def _parse_color(text: str) -> int | None:
    text = text.strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", text):
        return None
    return int(text, 16)


def _parse_member_ref(guild: discord.Guild, text: str) -> discord.Member | None:
    match = re.search(r"\d{15,20}", text)
    if not match:
        return None
    return guild.get_member(int(match.group()))


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9\-_ ]", "", name).strip().replace(" ", "-").lower()
    return slug or "familia"


# ---------------------------------------------------------------------------
# Ações reais no Discord (criar/editar cargo e canal)
# ---------------------------------------------------------------------------

async def _apply_role(guild: discord.Guild, fam: dict[str, Any]) -> discord.Role | None:
    name = fam.get("name") or "Família"
    emoji = fam.get("emoji") or ""
    display_name = f"{emoji} {name}".strip() if emoji else name
    color = discord.Color(fam["color"]) if fam.get("color") else discord.Color.default()

    role = guild.get_role(fam.get("role_id")) if fam.get("role_id") else None
    try:
        if role:
            await role.edit(name=display_name, colour=color, reason="VIP Família — atualização do cargo")
        else:
            role = await guild.create_role(
                name=display_name, colour=color, mentionable=False, reason="VIP Família — cargo criado pelo dono"
            )
            fam["role_id"] = role.id
            owner = guild.get_member(fam.get("owner_id"))
            if owner:
                try:
                    await owner.add_roles(role, reason="Dono da família")
                except Exception:
                    pass
        # emoji unicode do cargo só funciona em servidores com boost suficiente
        if emoji:
            try:
                await role.edit(unicode_emoji=emoji)
            except Exception:
                pass
        return role
    except discord.Forbidden:
        return role


async def _apply_voice_channel(guild: discord.Guild, fam: dict[str, Any]) -> discord.VoiceChannel | None:
    name = fam.get("name") or "Família"
    limit = fam.get("voice_limit") or 0
    role = guild.get_role(fam.get("role_id")) if fam.get("role_id") else None
    owner = guild.get_member(fam.get("owner_id"))
    category = guild.get_channel(fam.get("category_id")) if fam.get("category_id") else None

    overwrites = {guild.default_role: discord.PermissionOverwrite(connect=False, view_channel=False)}
    if role:
        overwrites[role] = discord.PermissionOverwrite(connect=True, view_channel=True, speak=True)
    if owner:
        overwrites[owner] = discord.PermissionOverwrite(connect=True, view_channel=True, speak=True)

    channel = guild.get_channel(fam.get("voice_channel_id")) if fam.get("voice_channel_id") else None
    try:
        if channel:
            await channel.edit(name=f"🔊│{name}", user_limit=limit, reason="VIP Família — atualização do canal")
        else:
            channel = await guild.create_voice_channel(
                name=f"🔊│{name}",
                category=category if isinstance(category, discord.CategoryChannel) else None,
                overwrites=overwrites,
                user_limit=limit,
                reason="VIP Família — canal criado pelo dono",
            )
            fam["voice_channel_id"] = channel.id
        return channel
    except discord.Forbidden:
        return channel


async def _rename_text_channel(guild: discord.Guild, fam: dict[str, Any]) -> None:
    text_channel_id = fam.get("text_channel_id")
    if not text_channel_id:
        return
    channel = guild.get_channel(text_channel_id)
    if not channel:
        return
    try:
        await channel.edit(name=f"família-{_slugify(fam.get('name') or 'familia')}")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Embeds
# ---------------------------------------------------------------------------

def _build_home_embed(guild: discord.Guild, fam: dict[str, Any]) -> discord.Embed:
    owner = guild.get_member(fam.get("owner_id"))
    role = guild.get_role(fam.get("role_id")) if fam.get("role_id") else None
    voice = guild.get_channel(fam.get("voice_channel_id")) if fam.get("voice_channel_id") else None

    embed = discord.Embed(color=(fam.get("color") or 0x2B2D31))
    embed.add_field(
        name="Dono",
        value=owner.mention if owner else f"`{fam.get('owner_id')}`",
        inline=False,
    )
    embed.add_field(name="Cargo", value=role.mention if role else "`Nenhum`", inline=True)
    embed.add_field(name="Canal", value=voice.mention if voice else "`Nenhum`", inline=True)
    embed.add_field(
        name="\u200b",
        value=(
            "Para adicionar alguém na família, use o comando:\n"
            "`addvipf @usuário/id`\n"
            "Para remover alguém da família, use o comando:\n"
            "`rmvipf @usuário/id`"
        ),
        inline=False,
    )
    if owner:
        embed.set_thumbnail(url=owner.display_avatar.url)
    embed.timestamp = datetime.now(timezone.utc)
    embed.set_footer(text="Página > Gerenciando cargos/call")
    return embed


def _build_role_preview_embed(fam: dict[str, Any]) -> discord.Embed:
    name = fam.get("name") or "`Nome do Cargo`"
    color = fam.get("color") or 0x2B2D31
    emoji = fam.get("emoji") or "`Nenhum`"
    embed = discord.Embed(
        title="Pré-visualização do Cargo",
        color=color,
    )
    embed.add_field(name="Nome", value=f"{fam.get('name') or '`Não definido`'}", inline=True)
    embed.add_field(name="Cor", value=f"`#{color:06X}`", inline=True)
    embed.add_field(name="Emoji", value=str(emoji), inline=True)
    embed.set_footer(text="Página > Criando Cargo")
    return embed


def _build_channel_preview_embed(fam: dict[str, Any]) -> discord.Embed:
    name = fam.get("name") or "`Não definido`"
    limit = fam.get("voice_limit") or 0
    embed = discord.Embed(title="Pré-visualização do Canal", color=(fam.get("color") or 0x2B2D31))
    embed.add_field(name="Nome da Call", value=str(name), inline=True)
    embed.add_field(name="Limite de Usuários", value=("`Sem limite`" if not limit else f"`{limit}`"), inline=True)
    embed.set_footer(text="Página > Criando Canal")
    return embed


def _build_manage_embed(guild: discord.Guild, fam: dict[str, Any]) -> discord.Embed:
    owner = guild.get_member(fam.get("owner_id"))
    role = guild.get_role(fam.get("role_id")) if fam.get("role_id") else None
    text_channel = guild.get_channel(fam.get("text_channel_id")) if fam.get("text_channel_id") else None

    members = role.members if role else []
    total_seconds = sum(_voice_seconds_now(fam, m.id) for m in members)

    embed = discord.Embed(color=(fam.get("color") or 0x2B2D31))
    embed.add_field(name="Dono", value=owner.mention if owner else f"`{fam.get('owner_id')}`", inline=False)
    embed.add_field(name="Membros", value=f"`{len(members)} membros`", inline=True)
    embed.add_field(name="Representantes", value=f"`{len(fam.get('representatives', []))} reps`", inline=True)
    embed.add_field(name="Tempo Call", value=f"`{_fmt_duration(total_seconds)}`", inline=False)
    embed.add_field(
        name="Chat Texto",
        value=text_channel.mention if text_channel else "`Não possui chat de texto`",
        inline=False,
    )
    embed.add_field(
        name="\u200b",
        value="**Representantes** podem adicionar e remover membros da família.",
        inline=False,
    )
    if owner:
        embed.set_thumbnail(url=owner.display_avatar.url)
    embed.timestamp = datetime.now(timezone.utc)
    embed.set_footer(text="Página > Gerenciando Família")
    return embed


def _build_representatives_embed(guild: discord.Guild, fam: dict[str, Any]) -> discord.Embed:
    reps = fam.get("representatives", [])
    lines = []
    for uid in reps:
        member = guild.get_member(uid)
        lines.append(f"• {member.mention if member else f'`{uid}`'}")
    embed = discord.Embed(
        title="Representantes da Família",
        description="\n".join(lines) if lines else "Nenhum representante definido.",
        color=(fam.get("color") or 0x2B2D31),
    )
    embed.set_footer(text=f"Página > Representantes ({len(reps)}/{MAX_REPRESENTATIVES})")
    return embed


def _family_roster(guild: discord.Guild, fam: dict[str, Any]) -> list[tuple[str, discord.Member | int]]:
    """Retorna lista de (categoria, membro_ou_id) na ordem Dono > Representantes > Membros."""
    role = guild.get_role(fam.get("role_id")) if fam.get("role_id") else None
    members = role.members if role else []
    reps = set(fam.get("representatives", []))
    owner_id = fam.get("owner_id")

    roster: list[tuple[str, discord.Member | int]] = [("Dono", guild.get_member(owner_id) or owner_id)]
    for m in members:
        if m.id == owner_id:
            continue
        roster.append(("Representante" if m.id in reps else "Membro", m))
    return roster


def _build_list_embed(guild: discord.Guild, fam: dict[str, Any], page: int) -> tuple[discord.Embed, int]:
    roster = _family_roster(guild, fam)
    total_pages = max(1, (len(roster) + MEMBERS_PER_PAGE - 1) // MEMBERS_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    chunk = roster[page * MEMBERS_PER_PAGE:(page + 1) * MEMBERS_PER_PAGE]

    grouped: dict[str, list[str]] = {"Dono": [], "Representantes": [], "Membros": []}
    label_map = {"Dono": "Dono", "Representante": "Representantes", "Membro": "Membros"}
    for category, entry in chunk:
        section = label_map[category]
        if isinstance(entry, discord.Member):
            seconds = _voice_seconds_now(fam, entry.id)
            grouped[section].append(f"{entry.mention} (`{entry.id}`)\n`{_fmt_duration(seconds)}`")
        else:
            grouped[section].append(f"`{entry}` (usuário saiu do servidor)")

    embed = discord.Embed(title="Membros da Família", color=(fam.get("color") or 0x2B2D31))
    for section in ("Dono", "Representantes", "Membros"):
        if grouped[section]:
            embed.add_field(name=section, value="\n\n".join(grouped[section]), inline=False)
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.timestamp = datetime.now(timezone.utc)
    embed.set_footer(text=f"Página {page + 1} de {total_pages}")
    return embed, total_pages


def _action_embed(guild: discord.Guild, member: discord.Member, role: discord.Role | None, added: bool) -> discord.Embed:
    embed = discord.Embed(
        description=(
            f"{'✅ Adicionado à família' if added else '❌ Removido da família'}: {member.mention}\n"
            f"Cargo: {role.mention if role else '`N/A`'}"
        ),
        color=0x2ECC71 if added else 0xE74C3C,
        timestamp=datetime.now(timezone.utc),
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    return embed


# ---------------------------------------------------------------------------
# Views — Painel principal
# ---------------------------------------------------------------------------

class OwnerHomeView(discord.ui.View):
    def __init__(self, bot: Any, guild_id: int, family_id: str, owner_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.guild_id = guild_id
        self.family_id = family_id
        self.owner_id = owner_id

    def _fam(self) -> dict[str, Any] | None:
        cfg = _cfg(self.bot, self.guild_id)
        return cfg.get("families", {}).get(self.family_id)

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Somente o dono da família pode usar este painel.", ephemeral=True)
            return False
        return True

    async def _refresh(self, interaction: discord.Interaction) -> None:
        fam = self._fam()
        if not fam:
            await interaction.response.edit_message(content="Família não encontrada.", embed=None, view=None)
            return
        embed = _build_home_embed(interaction.guild, fam)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Criar Cargo", style=discord.ButtonStyle.success, row=0)
    async def criar_cargo(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if not fam:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return
        view = RolePreviewView(self.bot, self.guild_id, self.family_id, self.owner_id)
        await interaction.response.edit_message(embed=_build_role_preview_embed(fam), view=view)

    @discord.ui.button(label="Criar Canal", style=discord.ButtonStyle.primary, row=0)
    async def criar_canal(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if not fam:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return
        view = ChannelPreviewView(self.bot, self.guild_id, self.family_id, self.owner_id)
        await interaction.response.edit_message(embed=_build_channel_preview_embed(fam), view=view)

    @discord.ui.button(label="Gerenciar Família", style=discord.ButtonStyle.secondary, row=0)
    async def gerenciar_familia(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if not fam:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return
        view = ManageFamilyView(self.bot, self.guild_id, self.family_id, self.owner_id)
        await interaction.response.edit_message(embed=_build_manage_embed(interaction.guild, fam), view=view)

    @discord.ui.button(label="Fechar", style=discord.ButtonStyle.danger, row=0)
    async def fechar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        try:
            await interaction.message.delete()
        except Exception:
            await interaction.response.edit_message(content="Painel fechado.", embed=None, view=None)


# ---------------------------------------------------------------------------
# Views — Criação/edição de Cargo (preview em tempo real)
# ---------------------------------------------------------------------------

class RolePreviewView(discord.ui.View):
    def __init__(self, bot: Any, guild_id: int, family_id: str, owner_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.guild_id = guild_id
        self.family_id = family_id
        self.owner_id = owner_id

    def _fam(self) -> dict[str, Any] | None:
        cfg = _cfg(self.bot, self.guild_id)
        return cfg.get("families", {}).get(self.family_id)

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Somente o dono da família pode usar este painel.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Editar Nome", style=discord.ButtonStyle.secondary, row=0)
    async def editar_nome(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        await interaction.response.send_message("Envie o nome do cargo/família:", ephemeral=True)
        msg = await _wait_for_reply(self.bot, interaction)
        if msg is None:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return
        fam = self._fam()
        if fam is None:
            return
        fam["name"] = msg.content.strip()[:80]
        _save(self.bot)
        await interaction.followup.send("Nome atualizado.", ephemeral=True)
        try:
            await interaction.message.edit(embed=_build_role_preview_embed(fam), view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Editar Cor", style=discord.ButtonStyle.secondary, row=0)
    async def editar_cor(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        await interaction.response.send_message("Envie a cor em hexadecimal (ex: `#FF0000`):", ephemeral=True)
        msg = await _wait_for_reply(self.bot, interaction)
        if msg is None:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return
        color = _parse_color(msg.content)
        if color is None:
            await interaction.followup.send("Cor inválida. Use o formato `#RRGGBB`.", ephemeral=True)
            return
        fam = self._fam()
        if fam is None:
            return
        fam["color"] = color
        _save(self.bot)
        await interaction.followup.send("Cor atualizada.", ephemeral=True)
        try:
            await interaction.message.edit(embed=_build_role_preview_embed(fam), view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Editar Emoji", style=discord.ButtonStyle.secondary, row=0)
    async def editar_emoji(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        await interaction.response.send_message(
            "Envie um emoji unicode (ex: 🔥). Emojis customizados do servidor não são suportados pelo Discord "
            "para cargos, apenas emojis padrão.",
            ephemeral=True,
        )
        msg = await _wait_for_reply(self.bot, interaction)
        if msg is None:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return
        emoji = msg.content.strip()
        if len(emoji) > 8:
            await interaction.followup.send("Emoji inválido.", ephemeral=True)
            return
        fam = self._fam()
        if fam is None:
            return
        fam["emoji"] = emoji
        _save(self.bot)
        await interaction.followup.send("Emoji atualizado.", ephemeral=True)
        try:
            await interaction.message.edit(embed=_build_role_preview_embed(fam), view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Confirmar", style=discord.ButtonStyle.success, row=1)
    async def confirmar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return
        if not fam.get("name"):
            await interaction.response.send_message("Defina ao menos o nome antes de confirmar.", ephemeral=True)
            return
        await interaction.response.defer()
        role = await _apply_role(interaction.guild, fam)
        _save(self.bot)
        if role is None:
            await interaction.followup.send("Não tenho permissão para criar/editar cargos.", ephemeral=True)
        home_view = OwnerHomeView(self.bot, self.guild_id, self.family_id, self.owner_id)
        await interaction.edit_original_response(embed=_build_home_embed(interaction.guild, fam), view=home_view)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.grey, row=1)
    async def voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.edit_message(content="Família não encontrada.", embed=None, view=None)
            return
        home_view = OwnerHomeView(self.bot, self.guild_id, self.family_id, self.owner_id)
        await interaction.response.edit_message(embed=_build_home_embed(interaction.guild, fam), view=home_view)


# ---------------------------------------------------------------------------
# Views — Criação/edição de Canal (preview em tempo real)
# ---------------------------------------------------------------------------

class ChannelPreviewView(discord.ui.View):
    def __init__(self, bot: Any, guild_id: int, family_id: str, owner_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.guild_id = guild_id
        self.family_id = family_id
        self.owner_id = owner_id

    def _fam(self) -> dict[str, Any] | None:
        cfg = _cfg(self.bot, self.guild_id)
        return cfg.get("families", {}).get(self.family_id)

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Somente o dono da família pode usar este painel.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Editar Nome", style=discord.ButtonStyle.secondary, row=0)
    async def editar_nome(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        await interaction.response.send_message("Envie o nome da call/família:", ephemeral=True)
        msg = await _wait_for_reply(self.bot, interaction)
        if msg is None:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return
        fam = self._fam()
        if fam is None:
            return
        fam["name"] = msg.content.strip()[:80]
        _save(self.bot)
        await interaction.followup.send("Nome atualizado.", ephemeral=True)
        try:
            await interaction.message.edit(embed=_build_channel_preview_embed(fam), view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Editar Limite", style=discord.ButtonStyle.secondary, row=0)
    async def editar_limite(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        await interaction.response.send_message("Envie o limite de usuários da call (`0` para sem limite):", ephemeral=True)
        msg = await _wait_for_reply(self.bot, interaction)
        if msg is None:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return
        val = msg.content.strip()
        if not val.isdigit() or int(val) > 99:
            await interaction.followup.send("Envie um número entre 0 e 99.", ephemeral=True)
            return
        fam = self._fam()
        if fam is None:
            return
        fam["voice_limit"] = int(val)
        _save(self.bot)
        await interaction.followup.send("Limite atualizado.", ephemeral=True)
        try:
            await interaction.message.edit(embed=_build_channel_preview_embed(fam), view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Confirmar", style=discord.ButtonStyle.success, row=1)
    async def confirmar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return
        if not fam.get("name"):
            await interaction.response.send_message("Defina ao menos o nome antes de confirmar.", ephemeral=True)
            return
        await interaction.response.defer()
        channel = await _apply_voice_channel(interaction.guild, fam)
        _save(self.bot)
        if channel is None:
            await interaction.followup.send("Não tenho permissão para criar/editar canais.", ephemeral=True)
        home_view = OwnerHomeView(self.bot, self.guild_id, self.family_id, self.owner_id)
        await interaction.edit_original_response(embed=_build_home_embed(interaction.guild, fam), view=home_view)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.grey, row=1)
    async def voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.edit_message(content="Família não encontrada.", embed=None, view=None)
            return
        home_view = OwnerHomeView(self.bot, self.guild_id, self.family_id, self.owner_id)
        await interaction.response.edit_message(embed=_build_home_embed(interaction.guild, fam), view=home_view)


# ---------------------------------------------------------------------------
# Views — Gerenciar Família
# ---------------------------------------------------------------------------

class ManageFamilyView(discord.ui.View):
    def __init__(self, bot: Any, guild_id: int, family_id: str, owner_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.guild_id = guild_id
        self.family_id = family_id
        self.owner_id = owner_id

    def _fam(self) -> dict[str, Any] | None:
        cfg = _cfg(self.bot, self.guild_id)
        return cfg.get("families", {}).get(self.family_id)

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Somente o dono da família pode usar este painel.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.grey, row=0)
    async def voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.edit_message(content="Família não encontrada.", embed=None, view=None)
            return
        home_view = OwnerHomeView(self.bot, self.guild_id, self.family_id, self.owner_id)
        await interaction.response.edit_message(embed=_build_home_embed(interaction.guild, fam), view=home_view)

    @discord.ui.button(label="Editar Nome", style=discord.ButtonStyle.primary, row=0)
    async def editar_nome(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        await interaction.response.send_message(
            "Envie o novo nome da família. Isso vai renomear o cargo e o chat de texto também.", ephemeral=True
        )
        msg = await _wait_for_reply(self.bot, interaction)
        if msg is None:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return
        fam = self._fam()
        if fam is None:
            return
        fam["name"] = msg.content.strip()[:80]
        _save(self.bot)

        guild = interaction.guild
        role = guild.get_role(fam.get("role_id")) if fam.get("role_id") else None
        if role:
            try:
                emoji = fam.get("emoji") or ""
                await role.edit(name=f"{emoji} {fam['name']}".strip())
            except Exception:
                pass
        await _rename_text_channel(guild, fam)
        _save(self.bot)

        await interaction.followup.send("Nome da família atualizado.", ephemeral=True)
        try:
            await interaction.message.edit(embed=_build_manage_embed(guild, fam), view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Representantes", style=discord.ButtonStyle.secondary, row=0)
    async def representantes(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return
        view = RepresentativesView(self.bot, self.guild_id, self.family_id, self.owner_id)
        await interaction.response.edit_message(embed=_build_representatives_embed(interaction.guild, fam), view=view)

    @discord.ui.button(label="Listar Família", style=discord.ButtonStyle.secondary, row=0)
    async def listar_familia(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return
        view = ListFamilyView(self.bot, self.guild_id, self.family_id, self.owner_id, page=0)
        embed, total_pages = _build_list_embed(interaction.guild, fam, 0)
        view.total_pages = total_pages
        view._update_buttons()
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Fechar", style=discord.ButtonStyle.danger, row=1)
    async def fechar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        try:
            await interaction.message.delete()
        except Exception:
            await interaction.response.edit_message(content="Painel fechado.", embed=None, view=None)


# ---------------------------------------------------------------------------
# Views — Representantes
# ---------------------------------------------------------------------------

class RepresentativesView(discord.ui.View):
    def __init__(self, bot: Any, guild_id: int, family_id: str, owner_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.guild_id = guild_id
        self.family_id = family_id
        self.owner_id = owner_id

    def _fam(self) -> dict[str, Any] | None:
        cfg = _cfg(self.bot, self.guild_id)
        return cfg.get("families", {}).get(self.family_id)

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Somente o dono da família pode usar este painel.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Adicionar", style=discord.ButtonStyle.success, row=0)
    async def adicionar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return
        if len(fam.get("representatives", [])) >= MAX_REPRESENTATIVES:
            await interaction.response.send_message(
                f"Limite de {MAX_REPRESENTATIVES} representantes atingido.", ephemeral=True
            )
            return

        await interaction.response.send_message("Mencione o usuário ou envie o ID dele:", ephemeral=True)
        msg = await _wait_for_reply(self.bot, interaction)
        if msg is None:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return
        member = _parse_member_ref(interaction.guild, msg.content)
        if not member:
            await interaction.followup.send("Usuário inválido ou não encontrado.", ephemeral=True)
            return
        if member.id == fam.get("owner_id"):
            await interaction.followup.send("O dono já gerencia a família.", ephemeral=True)
            return
        if member.id in fam.get("representatives", []):
            await interaction.followup.send("Esse usuário já é representante.", ephemeral=True)
            return

        fam.setdefault("representatives", []).append(member.id)
        role = interaction.guild.get_role(fam.get("role_id")) if fam.get("role_id") else None
        if role:
            try:
                await member.add_roles(role, reason="Adicionado como representante da família")
            except Exception:
                pass
        _save(self.bot)

        await interaction.followup.send(f"{member.mention} agora é representante da família.", ephemeral=True)
        try:
            await interaction.message.edit(embed=_build_representatives_embed(interaction.guild, fam), view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Remover", style=discord.ButtonStyle.danger, row=0)
    async def remover(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return
        if not fam.get("representatives"):
            await interaction.response.send_message("Não há representantes para remover.", ephemeral=True)
            return

        await interaction.response.send_message("Mencione o representante ou envie o ID dele:", ephemeral=True)
        msg = await _wait_for_reply(self.bot, interaction)
        if msg is None:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return
        match = re.search(r"\d{15,20}", msg.content)
        target_id = int(match.group()) if match else None
        if not target_id or target_id not in fam.get("representatives", []):
            await interaction.followup.send("Esse usuário não é representante.", ephemeral=True)
            return

        fam["representatives"].remove(target_id)
        _save(self.bot)

        member = interaction.guild.get_member(target_id)
        await interaction.followup.send(
            f"{member.mention if member else f'`{target_id}`'} não é mais representante.", ephemeral=True
        )
        try:
            await interaction.message.edit(embed=_build_representatives_embed(interaction.guild, fam), view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.grey, row=1)
    async def voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.edit_message(content="Família não encontrada.", embed=None, view=None)
            return
        view = ManageFamilyView(self.bot, self.guild_id, self.family_id, self.owner_id)
        await interaction.response.edit_message(embed=_build_manage_embed(interaction.guild, fam), view=view)


# ---------------------------------------------------------------------------
# Views — Listar Família (paginação + remover membro)
# ---------------------------------------------------------------------------

class ListFamilyView(discord.ui.View):
    def __init__(self, bot: Any, guild_id: int, family_id: str, owner_id: int, page: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.guild_id = guild_id
        self.family_id = family_id
        self.owner_id = owner_id
        self.page = page
        self.total_pages = 1
        self._update_buttons()

    def _fam(self) -> dict[str, Any] | None:
        cfg = _cfg(self.bot, self.guild_id)
        return cfg.get("families", {}).get(self.family_id)

    def _update_buttons(self) -> None:
        self.anterior.disabled = self.page <= 0
        self.proxima.disabled = self.page >= self.total_pages - 1

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Somente o dono da família pode usar este painel.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Anterior", style=discord.ButtonStyle.secondary, row=0)
    async def anterior(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.edit_message(content="Família não encontrada.", embed=None, view=None)
            return
        self.page = max(0, self.page - 1)
        embed, total_pages = _build_list_embed(interaction.guild, fam, self.page)
        self.total_pages = total_pages
        self._update_buttons()
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Próxima", style=discord.ButtonStyle.secondary, row=0)
    async def proxima(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.edit_message(content="Família não encontrada.", embed=None, view=None)
            return
        self.page = min(self.total_pages - 1, self.page + 1)
        embed, total_pages = _build_list_embed(interaction.guild, fam, self.page)
        self.total_pages = total_pages
        self._update_buttons()
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Remover Membro", style=discord.ButtonStyle.danger, row=1)
    async def remover_membro(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return

        await interaction.response.send_message("Mencione o membro ou envie o ID dele:", ephemeral=True)
        msg = await _wait_for_reply(self.bot, interaction)
        if msg is None:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return
        member = _parse_member_ref(interaction.guild, msg.content)
        if not member:
            await interaction.followup.send("Usuário inválido ou não encontrado.", ephemeral=True)
            return
        if member.id == fam.get("owner_id"):
            await interaction.followup.send("O dono da família não pode ser removido.", ephemeral=True)
            return

        role = interaction.guild.get_role(fam.get("role_id")) if fam.get("role_id") else None
        if not role or role not in member.roles:
            await interaction.followup.send("Esse usuário não faz parte da família.", ephemeral=True)
            return

        try:
            await member.remove_roles(role, reason=f"Removido da família por {interaction.user}")
        except Exception:
            pass
        if member.id in fam.get("representatives", []):
            fam["representatives"].remove(member.id)
        fam.get("voice_sessions", {}).pop(str(member.id), None)
        _save(self.bot)

        await interaction.channel.send(embed=_action_embed(interaction.guild, member, role, added=False), delete_after=5)
        await interaction.followup.send(f"{member.mention} removido da família.", ephemeral=True)

        embed, total_pages = _build_list_embed(interaction.guild, fam, self.page)
        self.total_pages = total_pages
        self._update_buttons()
        try:
            await interaction.message.edit(embed=embed, view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.grey, row=1)
    async def voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._check(interaction):
            return
        fam = self._fam()
        if fam is None:
            await interaction.response.edit_message(content="Família não encontrada.", embed=None, view=None)
            return
        view = ManageFamilyView(self.bot, self.guild_id, self.family_id, self.owner_id)
        await interaction.response.edit_message(embed=_build_manage_embed(interaction.guild, fam), view=view)


# ---------------------------------------------------------------------------
# Comandos (!vipf, addvipf, rmvipf)
# ---------------------------------------------------------------------------

class FamilyOwnerPanel(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.command(name="vipf")
    @commands.guild_only()
    async def vipf(self, ctx: commands.Context) -> None:
        cfg = _cfg(self.bot, ctx.guild.id)
        fam_id, fam = _find_family_by_owner(cfg, ctx.author.id)
        if not fam:
            await ctx.reply("Você não é dono de nenhuma família.", mention_author=False, delete_after=8)
            return
        if _ensure_family_fields(fam):
            _save(self.bot)
        embed = _build_home_embed(ctx.guild, fam)
        view = OwnerHomeView(self.bot, ctx.guild.id, fam_id, ctx.author.id)
        await ctx.reply(embed=embed, view=view, mention_author=False)

    @commands.command(name="addvipf")
    @commands.guild_only()
    async def addvipf(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        if member is None:
            await ctx.reply("Uso: `addvipf @usuário`", mention_author=False, delete_after=5)
            return
        cfg = _cfg(self.bot, ctx.guild.id)
        fam_id, fam = _find_family_by_manager(cfg, ctx.author.id)
        if not fam:
            await ctx.reply("Você não é dono nem representante de uma família.", mention_author=False, delete_after=5)
            return
        _ensure_family_fields(fam)
        role = ctx.guild.get_role(fam.get("role_id")) if fam.get("role_id") else None
        if not role:
            await ctx.reply("O cargo da família ainda não foi criado. Use `!vipf` e clique em Criar Cargo.",
                             mention_author=False, delete_after=5)
            return
        if member.id == fam.get("owner_id") or role in member.roles:
            await ctx.reply("Esse usuário já faz parte da família.", mention_author=False, delete_after=5)
            return
        try:
            await member.add_roles(role, reason=f"Adicionado à família por {ctx.author}")
        except discord.Forbidden:
            await ctx.reply("Sem permissão para gerenciar esse cargo.", mention_author=False, delete_after=5)
            return
        _save(self.bot)
        await ctx.send(embed=_action_embed(ctx.guild, member, role, added=True), delete_after=5)
        try:
            await ctx.message.delete()
        except Exception:
            pass

    @commands.command(name="rmvipf")
    @commands.guild_only()
    async def rmvipf(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        if member is None:
            await ctx.reply("Uso: `rmvipf @usuário`", mention_author=False, delete_after=5)
            return
        cfg = _cfg(self.bot, ctx.guild.id)
        fam_id, fam = _find_family_by_manager(cfg, ctx.author.id)
        if not fam:
            await ctx.reply("Você não é dono nem representante de uma família.", mention_author=False, delete_after=5)
            return
        _ensure_family_fields(fam)
        if member.id == fam.get("owner_id"):
            await ctx.reply("O dono da família não pode ser removido.", mention_author=False, delete_after=5)
            return
        role = ctx.guild.get_role(fam.get("role_id")) if fam.get("role_id") else None
        if not role or role not in member.roles:
            await ctx.reply("Esse usuário não faz parte da família.", mention_author=False, delete_after=5)
            return
        try:
            await member.remove_roles(role, reason=f"Removido da família por {ctx.author}")
        except discord.Forbidden:
            await ctx.reply("Sem permissão para gerenciar esse cargo.", mention_author=False, delete_after=5)
            return
        if member.id in fam.get("representatives", []):
            fam["representatives"].remove(member.id)
        fam.get("voice_sessions", {}).pop(str(member.id), None)
        _save(self.bot)
        await ctx.send(embed=_action_embed(ctx.guild, member, role, added=False), delete_after=5)
        try:
            await ctx.message.delete()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Rastreamento de tempo em call (para o "Tempo Call" / "Listar Família")
# ---------------------------------------------------------------------------

class FamilyVoiceTracker(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if before.channel == after.channel:
            return
        cfg = _cfg(self.bot, member.guild.id)
        changed = False
        for fam in cfg.get("families", {}).values():
            voice_id = fam.get("voice_channel_id")
            if not voice_id:
                continue
            _ensure_family_fields(fam)
            sessions = fam.setdefault("voice_sessions", {})
            totals = fam.setdefault("voice_total", {})
            uid = str(member.id)

            entered = after.channel and after.channel.id == voice_id
            left = before.channel and before.channel.id == voice_id and not entered

            if entered and uid not in sessions:
                sessions[uid] = _now_iso()
                changed = True
            elif left and uid in sessions:
                started = _parse_iso(sessions.pop(uid))
                if started:
                    elapsed = int((datetime.now(timezone.utc) - started).total_seconds())
                    totals[uid] = totals.get(uid, 0) + elapsed
                changed = True
        if changed:
            _save(self.bot)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(FamilyOwnerPanel(bot))
    await bot.add_cog(FamilyVoiceTracker(bot))