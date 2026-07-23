from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import aiohttp
import discord
from discord.ext import commands, tasks
from discord.http import Route

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "VIP Família",
    "description": "Criação e gerenciamento de famílias, com ranking e limpeza automática por inatividade.",
}

SECTION = "config_familias"
TITLE = "VIP Família"
DESCRIPTION = "Criação e gerenciamento de famílias, com ranking e limpeza automática por inatividade."

DEFAULTS: dict[str, Any] = {
    "logs_channel_id": None,
    "rank_channel_id": None,
    "rank_message_id": None,
    "rank_banner_url": None,
    "rank_color": 0x9B59B6,
    "absence_days": 0,
    "next_family_id": 1,
    "families": {},
}

_RANK_MEDALS = ["<:Gemini_Generated_Image_h7ne4wh7n:1525834308244471889>", "🥈", "<:Gemini_Generated_Image_gthzyggth:1525834399113805945>"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = value.copy() if isinstance(value, dict) else value
            changed = True
    if changed:
        bot.save_guild_config()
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


def _channel_display(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "`Não definido`"
    channel = guild.get_channel(channel_id)
    return channel.mention if channel else "`Canal removido`"


def _absence_display(days: int) -> str:
    if not days:
        return "`Desativado`"
    return f"`{days} dia(s)`"


def _color_display(color: int) -> str:
    return f"`#{color:06X}`"


_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")

_PROBE_HEADERS = {
    # Vários CDNs (ex: Imgur) bloqueiam requisições sem um User-Agent "de navegador".
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
}


async def _probe_image_url(url: str) -> tuple[bool, str | None]:
    """Confere se a URL realmente aponta pra uma imagem/gif acessível
    publicamente, ANTES de salvar como banner. Evita salvar um link
    quebrado que só vai falhar 10 minutos depois, no rank."""
    timeout = aiohttp.ClientTimeout(total=8)
    try:
        async with aiohttp.ClientSession(timeout=timeout, headers=_PROBE_HEADERS) as session:
            async def _check(method: str) -> tuple[bool, str | None]:
                async with session.request(method, url, allow_redirects=True) as resp:
                    if resp.status >= 400:
                        return False, f"HTTP {resp.status}"
                    content_type = resp.headers.get("Content-Type", "")
                    if content_type.startswith("image/"):
                        return True, None
                    # Alguns CDNs não mandam Content-Type correto em respostas
                    # de HEAD/redirect — nesse caso, confia na extensão do link.
                    if url.lower().split("?")[0].endswith(_IMAGE_EXTENSIONS):
                        return True, None
                    return False, f"Content-Type inesperado: `{content_type or 'desconhecido'}`"

            try:
                ok, reason = await _check("HEAD")
            except aiohttp.ClientError:
                ok, reason = False, "Falha de conexão"

            if not ok:
                # HEAD pode falhar (405, 403 de anti-bot, etc.) mesmo em links
                # válidos — tenta um GET completo como fallback antes de desistir.
                try:
                    ok, reason = await _check("GET")
                except aiohttp.ClientError:
                    ok, reason = False, reason or "Falha de conexão"

            return ok, reason
    except asyncio.TimeoutError:
        return False, "Tempo esgotado ao tentar acessar a imagem"
    except Exception as exc:  # noqa: BLE001
        return False, f"Erro inesperado: {exc}"


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


async def _log_action(guild: discord.Guild, bot: Any, message: str) -> None:
    cfg = _cfg(bot, guild.id)
    channel_id = cfg.get("logs_channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if not channel:
        return
    embed = discord.Embed(description=message, color=0x3498DB, timestamp=datetime.now(timezone.utc))
    embed.set_footer(text="VIP Família • Logs")
    try:
        await channel.send(embed=embed)
    except Exception:
        pass


async def _delete_family(guild: discord.Guild, bot: Any, fam: dict[str, Any], reason: str = "Família removida") -> None:
    role = guild.get_role(fam.get("role_id"))
    voice_channel = guild.get_channel(fam.get("voice_channel_id"))
    text_channel_id = fam.get("text_channel_id")
    text_channel = guild.get_channel(text_channel_id) if text_channel_id else None

    for obj in (voice_channel, text_channel):
        if obj:
            try:
                await obj.delete(reason=reason)
            except Exception:
                pass
    if role:
        try:
            await role.delete(reason=reason)
        except Exception:
            pass

    owner = guild.get_member(fam.get("owner_id"))
    owner_display = owner.mention if owner else f"`{fam.get('owner_id')}`"
    await _log_action(guild, bot, f"🗑️ Família removida — Dono: {owner_display} | Motivo: {reason}")


async def _refresh_panel(bot: Any, guild: discord.Guild, message: discord.Message | None, owner_id: int) -> None:
    if message is None:
        return
    embed, view = await build_panel(guild, bot, bot.get_guild_config(guild.id), owner_id=owner_id)
    try:
        await message.edit(embed=embed, view=view)
    except discord.HTTPException:
        pass


def _build_family_detail_embed(guild: discord.Guild, fam: dict[str, Any]) -> discord.Embed:
    """Monta o embed de detalhes/gerenciamento de uma família específica (visão do admin)."""
    owner = guild.get_member(fam.get("owner_id"))
    role = guild.get_role(fam.get("role_id"))
    voice_channel = guild.get_channel(fam.get("voice_channel_id"))
    text_channel_id = fam.get("text_channel_id")
    text_channel = guild.get_channel(text_channel_id) if text_channel_id else None
    category = guild.get_channel(fam.get("category_id"))

    embed = discord.Embed(
        title=f"{guild.name} - Gerenciando Família",
        color=0x2B2D31,
    )
    embed.add_field(
        name="<:info:1513674628629794889> Informações",
        value=(
            f"Dono da FML: {owner.mention if owner else '`N/A`'}\n"
            f"Nome da FML: {fam.get('name') or '`N/A`'}\n"
            f"Call da FML: {voice_channel.mention if voice_channel else '`N/A`'}\n"
            f"Cargo: {role.mention if role else '`N/A`'} | Categoria: {category.mention if category else '`N/A`'}\n"
            f"Chat da FML: {text_channel.mention if text_channel else '`N/A`'}"
        ),
        inline=False,
    )
    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=(
            "> Você pode trocar o dono da família ou excluí-la. "
            "Ao trocar o dono da família, ele será removido dela."
        ),
        inline=False,
    )
    embed.timestamp = datetime.now(timezone.utc)
    embed.set_footer(text="Página: Gerenciando Família")
    return embed


# ---------------------------------------------------------------------------
# Ranking — tempo de call
# ---------------------------------------------------------------------------

def _format_duration(total_seconds: float) -> str:
    total_seconds = int(total_seconds)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    hours_str = f"{hours:,}".replace(",", ".")
    return f"{hours_str} h, {minutes} m, {seconds} s"


def _family_total_seconds(fam: dict[str, Any], live_extra: dict[str, float] | None = None) -> float:
    total = sum(fam.get("call_seconds", {}).values())
    if live_extra:
        total += sum(live_extra.values())
    return total


def _family_creators_mentions(
    fam: dict[str, Any],
    live_extra: dict[str, float] | None = None,
    limit: int = 10,
) -> str:
    call_seconds: dict[str, float] = dict(fam.get("call_seconds", {}))
    if live_extra:
        for uid, secs in live_extra.items():
            call_seconds[uid] = call_seconds.get(uid, 0) + secs

    ranked = sorted(
        ((uid, secs) for uid, secs in call_seconds.items() if secs > 0),
        key=lambda item: item[1],
        reverse=True,
    )
    mentions = [f"<@{uid}>" for uid, _ in ranked[:limit]]
    if not mentions:
        owner_id = fam.get("owner_id")
        return f"<@{owner_id}>" if owner_id else "`N/A`"
    return ", ".join(mentions)


def _build_rank_text(
    guild: discord.Guild,
    cfg: dict[str, Any],
    live_seconds: dict[str, dict[str, float]] | None = None,
) -> str:
    families: dict[str, Any] = cfg.get("families", {})
    live_seconds = live_seconds or {}

    def total_for(fam_id: str) -> float:
        return _family_total_seconds(families[fam_id], live_seconds.get(fam_id))

    ranked_family_ids = sorted(families.keys(), key=total_for, reverse=True)[:10]

    lines = ["## <:group:1525207966259613707> Famílias - Ranking de Horas em Call", ""]

    if not ranked_family_ids:
        lines.append("Nenhuma família cadastrada ainda.")
        return "\n".join(lines)

    for idx, fam_id in enumerate(ranked_family_ids):
        fam = families[fam_id]
        role = guild.get_role(fam.get("role_id"))
        role_display = role.mention if role else "`Cargo removido`"
        member_count = len(role.members) if role else 0
        prefix = _RANK_MEDALS[idx] if idx < 3 else f"`#{idx + 1}`"
        fam_live = live_seconds.get(fam_id)
        total_seconds = _family_total_seconds(fam, fam_live)

        lines.append(f"{prefix} {role_display} `{member_count}`")
        lines.append(f"* <:clock1:1525206936658645143> **Tempo: {_format_duration(total_seconds)}**")
        lines.append(f"* <:user:1525207174123487412> **Criadores: {_family_creators_mentions(fam, fam_live)}**")
        lines.append("")

    return "\n".join(lines).rstrip()


def _is_signed_discord_url(url: str) -> bool:
    """Detecta se é uma URL de anexo do Discord com assinatura temporária
    (parâmetros ex/is/hm), que expira ~24h após a geração."""
    return ("cdn.discordapp.com" in url or "media.discordapp.net" in url) and (
        "ex=" in url and "is=" in url and "hm=" in url
    )


async def _refresh_banner_url(bot: Any, url: str) -> str:
    """Renova uma URL de anexo do Discord que já expirou/está prestes a expirar,
    usando o endpoint oficial de refresh de anexos. Se não for uma URL assinada,
    ou se o refresh falhar por qualquer motivo, retorna a URL original."""
    if not url or not _is_signed_discord_url(url):
        return url

    route = Route("POST", "/attachments/refresh-urls")
    try:
        data = await bot.http.request(route, json={"attachment_urls": [url]})
        refreshed = data.get("refreshed_urls", [])
        if refreshed:
            return refreshed[0].get("refreshed", url)
    except Exception:
        pass
    return url


async def _build_rank_components(
    bot: Any,
    guild: discord.Guild,
    cfg: dict[str, Any],
    live_seconds: dict[str, dict[str, float]] | None = None,
) -> list[dict[str, Any]]:
    """Monta o payload de Components V2: UM ÚNICO container com o texto do rank
    (com thumbnail do ícone do servidor) e, logo abaixo, separado por um
    Separator, o banner via Media Gallery — tudo dentro do mesmo container."""
    rank_text = _build_rank_text(guild, cfg, live_seconds)

    icon_url = guild.icon.url if guild.icon else "https://cdn.discordapp.com/embed/avatars/0.png"

    container_components: list[dict[str, Any]] = [
        {
            "type": 9,  # Section
            "components": [
                {"type": 10, "content": rank_text},  # Text Display
            ],
            "accessory": {"type": 11, "media": {"url": icon_url}},  # Thumbnail
        }
    ]

    banner_url = cfg.get("rank_banner_url")
    if banner_url:
        fresh_url = await _refresh_banner_url(bot, banner_url)
        if fresh_url != banner_url:
            cfg["rank_banner_url"] = fresh_url
            _save(bot)
            banner_url = fresh_url

        container_components.append({"type": 14})  # Separator
        container_components.append(
            {
                "type": 12,  # Media Gallery
                "items": [{"media": {"url": banner_url}}],
            }
        )

    return [
        {
            "type": 17,  # Container
            "accent_color": cfg.get("rank_color", 0x9B59B6),
            "components": container_components,
        }
    ]


async def _send_new_rank_message(
    bot: Any,
    channel: discord.abc.Messageable,
    old_message_id: int | None,
    components: list[dict[str, Any]],
) -> int | None:
    """Sempre apaga a mensagem de rank anterior (se existir) e manda uma nova —
    em vez de editar a existente."""
    if old_message_id:
        route = Route(
            "DELETE",
            "/channels/{channel_id}/messages/{message_id}",
            channel_id=channel.id,
            message_id=old_message_id,
        )
        try:
            await bot.http.request(route)
        except discord.HTTPException:
            pass  # já tinha sido apagada / não encontrada — segue pra criar a nova

    payload = {"flags": 1 << 15, "components": components}  # IS_COMPONENTS_V2
    route = Route("POST", "/channels/{channel_id}/messages", channel_id=channel.id)
    try:
        data = await bot.http.request(route, json=payload)
        return int(data["id"])
    except discord.HTTPException:
        return None


# ---------------------------------------------------------------------------
# Panel builder
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg = _cfg(bot, guild.id)
    families_count = len(cfg.get("families", {}))

    embed = discord.Embed(
        title="Painel de VIP Família",
        color=0x5865F2,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Informações",
        value=(
            f"Canal Logs: {_channel_display(guild, cfg.get('logs_channel_id'))}\n"
            f"Canal Rank: {_channel_display(guild, cfg.get('rank_channel_id'))}\n"
            f"Banner Rank: {'`Definido`' if cfg.get('rank_banner_url') else '`Não definido`'}\n"
            f"Cor do Rank: {_color_display(cfg.get('rank_color', 0x9B59B6))}\n"
            f"Famílias: {'`Não definido`' if families_count == 0 else f'`{families_count}`'}\n"
            f"Tempo Ausência: {_absence_display(cfg.get('absence_days', 0))}"
        ),
        inline=False,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=(
            "> O rank é enviado usando Components V2 e atualizado automaticamente a cada 10 minutos. "
            "Se nenhum membro da família entrar em call durante o período de tempo de ausência, "
            "a família será deletada."
        ),
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    embed.timestamp = datetime.now(timezone.utc)
    if bot.user and bot.user.display_avatar:
        embed.set_footer(text="Página: VIP Família", icon_url=bot.user.display_avatar.url)
    else:
        embed.set_footer(text="Página: VIP Família")

    view = ConfigView(bot, owner_id or 0, "help_channels", guild_id=guild.id)
    return embed, view


# ---------------------------------------------------------------------------
# Config View
# ---------------------------------------------------------------------------

class ConfigView(discord.ui.View):
    def __init__(
        self,
        bot: Any,
        owner_id: int,
        module_slug: str,
        *,
        guild_id: int | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

        # Row 0 — navegação e ações principais
        self.add_item(_BackButton(module_slug))
        self.add_item(_AddFamilyButton())
        self.add_item(_ManageFamiliesButton())
        self.add_item(_SetChannelButton("logs_channel_id", "Setar Logs", row=0))
        self.add_item(_SetRankChannelButton())

        # Row 1 — ausência, cor e reset
        self.add_item(_AbsenceButton())
        self.add_item(_RankColorButton())
        self.add_item(_ResetButton())


class _BackButton(discord.ui.Button):
    def __init__(self, module_slug: str) -> None:
        super().__init__(
            label="Voltar",
            style=discord.ButtonStyle.primary,
            row=0,
        )
        self.module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        from bot.exts.backend.menu import go_back_to_module
        await go_back_to_module(interaction, self.module_slug)


# ---------------------------------------------------------------------------
# Setar Logs
# ---------------------------------------------------------------------------

class _SetChannelButton(discord.ui.Button):
    def __init__(self, key: str, label: str, row: int) -> None:
        super().__init__(label=label, style=discord.ButtonStyle.secondary, row=row)
        self.key = key

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"Definir — {self.label}",
            description="Mencione o canal no chat ou envie o ID. Escreva `resetar` para limpar.",
            color=0x3498DB,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "resetar":
            cfg[self.key] = None
            _save(view.bot)
            await interaction.followup.send("Canal removido.", ephemeral=True)
        else:
            match = re.search(r"\d{15,20}", val)
            if match:
                channel_id = int(match.group())
                channel = interaction.guild.get_channel(channel_id)
                if channel and isinstance(channel, discord.TextChannel):
                    cfg[self.key] = channel_id
                    _save(view.bot)
                    await interaction.followup.send(f"Canal definido: {channel.mention}", ephemeral=True)
                else:
                    await interaction.followup.send("Canal de texto não encontrado.", ephemeral=True)
            else:
                await interaction.followup.send("Mencione o canal ou envie um ID válido.", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Canal Rank (canal + banner)
# ---------------------------------------------------------------------------

class _SetRankChannelButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canal Rank", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Definir — Canal Rank",
            description=(
                "Mencione o canal onde o ranking será enviado, ou envie o ID.\n"
                "Escreva `resetar` para limpar o canal e o banner."
            ),
            color=0x3498DB,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            channel_msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = channel_msg.content.strip()
        try:
            await channel_msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "resetar":
            cfg["rank_channel_id"] = None
            cfg["rank_message_id"] = None
            cfg["rank_banner_url"] = None
            _save(view.bot)
            await interaction.followup.send("Canal e banner do rank removidos.", ephemeral=True)
            await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)
            return

        match = re.search(r"\d{15,20}", val)
        if not match:
            await interaction.followup.send("Mencione o canal ou envie um ID válido.", ephemeral=True)
            return

        channel_id = int(match.group())
        rank_channel = interaction.guild.get_channel(channel_id)
        if not rank_channel or not isinstance(rank_channel, discord.TextChannel):
            await interaction.followup.send("Canal de texto não encontrado.", ephemeral=True)
            return

        cfg["rank_channel_id"] = channel_id
        cfg["rank_message_id"] = None
        _save(view.bot)

        rank_color = cfg.get("rank_color", 0x9B59B6)
        banner_prompt = discord.Embed(
            title="Definir — Banner do Ranking",
            description=(
                f"Canal definido: {rank_channel.mention}\n\n"
                "Agora envie o **link direto** da imagem/gif do banner do ranking.\n"
                "Escreva `pular` para não definir um banner agora."
            ),
            color=rank_color,
        )
        await interaction.followup.send(embed=banner_prompt, ephemeral=True)

        try:
            banner_msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=120.0)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                "Tempo esgotado ao aguardar o banner. Clique em **Canal Rank** novamente para defini-lo.",
                ephemeral=True,
            )
            await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)
            return

        banner_content = banner_msg.content.strip()
        banner_url: str | None = None
        invalid_link = False

        if banner_content.lower() in ("pular", "skip", ""):
            banner_url = None
        elif banner_content.startswith("http://") or banner_content.startswith("https://"):
            banner_url = banner_content
        else:
            invalid_link = True

        try:
            await banner_msg.delete()
        except Exception:
            pass

        if invalid_link:
            await interaction.followup.send(
                "Isso não parece um link válido (precisa começar com `http://` ou `https://`), "
                "o banner não foi definido.",
                ephemeral=True,
            )
            await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)
            return

        if banner_url:
            # Valida se a imagem realmente carrega ANTES de salvar — é aqui que
            # pegamos links quebrados / imagens que o Discord não consegue exibir.
            ok, reason = await _probe_image_url(banner_url)
            if not ok:
                await interaction.followup.send(
                    embed=discord.Embed(
                        title="⚠️ Não consegui carregar essa imagem",
                        description=(
                            f"Motivo: `{reason or 'desconhecido'}`\n\n"
                            "O banner **não foi salvo**. Verifique se o link é público e aponta direto "
                            "para o arquivo de imagem/gif (não para uma página, como um link de imgur.com/xxxx "
                            "sem ser o link direto). Clique em **Canal Rank** novamente para tentar de novo."
                        ),
                        color=0xE74C3C,
                    ),
                    ephemeral=True,
                )
                await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)
                return

        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["rank_banner_url"] = banner_url
        _save(view.bot)

        if banner_url:
            preview = discord.Embed(
                title="✅ Banner definido com sucesso!",
                color=rank_color,
            )
            preview.set_image(url=banner_url)
            await interaction.followup.send(embed=preview, ephemeral=True)
        else:
            await interaction.followup.send("Nenhum banner definido.", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Ausência
# ---------------------------------------------------------------------------

class _AbsenceButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Ausência", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Definir — Tempo de Ausência",
            description=(
                "Envie o número de dias sem atividade (sem ninguém entrar na call da família) "
                "para que ela seja deletada automaticamente.\nDigite `0` para desativar a limpeza automática."
            ),
            color=0x3498DB,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        if not val.isdigit():
            await interaction.followup.send("Envie apenas um número.", ephemeral=True)
            return

        days = int(val)
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["absence_days"] = days
        _save(view.bot)
        await interaction.followup.send(
            f"Tempo de ausência definido para `{days}` dia(s)." if days else "Limpeza automática desativada.",
            ephemeral=True,
        )
        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Cor do Rank
# ---------------------------------------------------------------------------

class _RankColorButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Cor do Rank", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        current = cfg.get("rank_color", 0x9B59B6)

        embed = discord.Embed(
            title="Definir — Cor do Rank",
            description=(
                f"Cor atual: {_color_display(current)}\n\n"
                "Envie o código hexadecimal da nova cor (ex: `#9B59B6` ou `9B59B6`).\n"
                "Escreva `resetar` para voltar à cor padrão."
            ),
            color=current,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "resetar":
            cfg["rank_color"] = DEFAULTS["rank_color"]
            _save(view.bot)
            await interaction.followup.send("Cor resetada para o padrão.", ephemeral=True)
        else:
            hex_val = val.lstrip("#").strip()
            if not re.fullmatch(r"[0-9a-fA-F]{6}", hex_val):
                await interaction.followup.send(
                    "Cor inválida. Envie um hexadecimal de 6 dígitos, ex: `#9B59B6`.",
                    ephemeral=True,
                )
                return
            new_color = int(hex_val, 16)
            cfg["rank_color"] = new_color
            _save(view.bot)
            preview = discord.Embed(
                title="✅ Cor atualizada",
                description=f"Nova cor do rank: {_color_display(new_color)}",
                color=new_color,
            )
            await interaction.followup.send(embed=preview, ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Adicionar Família (modal)
# ---------------------------------------------------------------------------

class _AddFamilyButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Adicionar Família", style=discord.ButtonStyle.success, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        modal = _CreateFamilyModal(view.bot, view, interaction.message)
        await interaction.response.send_modal(modal)


class _CreateFamilyModal(discord.ui.Modal, title="Criar nova Família"):
    owner_id_input = discord.ui.TextInput(
        label="ID do Dono da Família",
        placeholder="1044966193808801812",
        required=True,
        max_length=20,
    )
    category_id_input = discord.ui.TextInput(
        label="ID da Categoria da Família",
        placeholder="Categoria para criar a call da família",
        required=True,
        max_length=20,
    )
    separator_role_input = discord.ui.TextInput(
        label="ID do Cargo Separador (opcional)",
        placeholder="Informe o ID do cargo separador (opcional)",
        required=False,
        max_length=20,
    )
    text_channel_input = discord.ui.TextInput(
        label="A família terá canal de texto?",
        placeholder="Digite sim ou não",
        required=True,
        max_length=5,
    )

    def __init__(self, bot: Any, view: "ConfigView", panel_message: discord.Message | None) -> None:
        super().__init__()
        self.bot = bot
        self.view = view
        self.panel_message = panel_message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await _handle_create_family(
            interaction,
            self.bot,
            self.view,
            self.panel_message,
            str(self.owner_id_input.value),
            str(self.category_id_input.value),
            str(self.separator_role_input.value or ""),
            str(self.text_channel_input.value),
        )


async def _handle_create_family(
    interaction: discord.Interaction,
    bot: Any,
    view: "ConfigView",
    panel_message: discord.Message | None,
    owner_raw: str,
    category_raw: str,
    separator_raw: str,
    text_channel_raw: str,
) -> None:
    guild = interaction.guild
    errors: list[str] = []

    owner_match = re.search(r"\d{15,20}", owner_raw)
    owner = guild.get_member(int(owner_match.group())) if owner_match else None
    if not owner:
        errors.append("Dono da família inválido ou não encontrado no servidor.")

    category_match = re.search(r"\d{15,20}", category_raw)
    category = guild.get_channel(int(category_match.group())) if category_match else None
    if not category or not isinstance(category, discord.CategoryChannel):
        errors.append("Categoria inválida ou não encontrada.")

    separator_role: discord.Role | None = None
    if separator_raw and separator_raw.strip():
        sep_match = re.search(r"\d{15,20}", separator_raw)
        separator_role = guild.get_role(int(sep_match.group())) if sep_match else None
        if not separator_role:
            errors.append("Cargo separador inválido ou não encontrado.")

    text_channel_clean = text_channel_raw.strip().lower()
    has_text_channel = False
    if text_channel_clean in ("sim", "s", "yes"):
        has_text_channel = True
    elif text_channel_clean in ("não", "nao", "n", "no"):
        has_text_channel = False
    else:
        errors.append("Resposta inválida para canal de texto (digite `sim` ou `não`).")

    if errors:
        embed = discord.Embed(
            title="❌ Erro ao criar família",
            description="\n".join(f"• {e}" for e in errors),
            color=0xE74C3C,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)

    cfg = _cfg(bot, guild.id)

    for fam in cfg["families"].values():
        if fam["owner_id"] == owner.id:
            await interaction.followup.send("Este usuário já possui uma família.", ephemeral=True)
            return

    family_id = cfg["next_family_id"]
    cfg["next_family_id"] = family_id + 1

    try:
        role = await guild.create_role(
            name=f"👑 Família de {owner.display_name}",
            mentionable=False,
            reason=f"VIP Família — criada por {interaction.user}",
        )
        if separator_role:
            try:
                new_position = max(1, separator_role.position - 1)
                await role.edit(position=new_position)
            except discord.HTTPException:
                pass
    except discord.Forbidden:
        await interaction.followup.send("Não tenho permissão para criar cargos.", ephemeral=True)
        return

    # A call fica visível pra todo mundo na lista de canais (view_channel=True
    # pro @everyone), mas só quem tem o cargo da família consegue entrar
    # (connect=True apenas pro cargo/dono; @everyone com connect=False).
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(connect=False, view_channel=True),
        role: discord.PermissionOverwrite(connect=True, view_channel=True, speak=True),
        owner: discord.PermissionOverwrite(connect=True, view_channel=True, speak=True),
    }

    try:
        voice_channel = await guild.create_voice_channel(
            name=f"🔊│Família de {owner.display_name}",
            category=category,
            overwrites=overwrites,
            reason="VIP Família",
        )
    except discord.Forbidden:
        try:
            await role.delete(reason="Falha ao criar canais da família")
        except Exception:
            pass
        await interaction.followup.send("Não tenho permissão para criar canais.", ephemeral=True)
        return

    text_channel = None
    if has_text_channel:
        text_overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            role: discord.PermissionOverwrite(view_channel=True, send_messages=True),
            owner: discord.PermissionOverwrite(view_channel=True, send_messages=True),
        }
        try:
            text_channel = await guild.create_text_channel(
                name=f"família-{owner.display_name}",
                category=category,
                overwrites=text_overwrites,
                reason="VIP Família",
            )
        except discord.Forbidden:
            pass

    try:
        await owner.add_roles(role, reason="Dono da família")
    except discord.Forbidden:
        pass

    now = _now_iso()
    cfg["families"][str(family_id)] = {
        "id": family_id,
        "owner_id": owner.id,
        "name": None,
        "category_id": category.id,
        "separator_role_id": separator_role.id if separator_role else None,
        "has_text_channel": has_text_channel,
        "role_id": role.id,
        "voice_channel_id": voice_channel.id,
        "text_channel_id": text_channel.id if text_channel else None,
        "created_at": now,
        "last_activity": now,
        "call_seconds": {},
    }
    _save(bot)

    log_msg = f"👨‍👩‍👧 Família criada — Dono: {owner.mention} | Call: {voice_channel.mention}"
    if text_channel:
        log_msg += f" | Texto: {text_channel.mention}"
    await _log_action(guild, bot, log_msg)

    await interaction.followup.send(f"Família de {owner.mention} criada com sucesso!", ephemeral=True)
    await _refresh_panel(bot, guild, panel_message, view.owner_id)


# ---------------------------------------------------------------------------
# Gerenciar Famílias
# ---------------------------------------------------------------------------

class _ManageFamiliesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Gerenciar Famílias", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        families = cfg.get("families", {})
        if not families:
            await interaction.response.send_message("Nenhuma família cadastrada ainda.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Gerenciar Famílias",
            description="Selecione uma família abaixo para ver os detalhes ou removê-la.",
            color=0x3498DB,
        )
        manage_view = _ManageFamiliesView(view.bot, view.owner_id, interaction.guild, families)
        await interaction.response.send_message(embed=embed, view=manage_view, ephemeral=True)


class _FamilySelect(discord.ui.Select):
    def __init__(self, bot: Any, guild: discord.Guild, families: dict[str, Any]) -> None:
        options = []
        for fam_id, fam in list(families.items())[:25]:
            owner = guild.get_member(fam.get("owner_id"))
            owner_name = owner.display_name if owner else f"ID {fam.get('owner_id')}"
            options.append(discord.SelectOption(label=f"Família de {owner_name}", value=fam_id))
        super().__init__(placeholder="Selecione uma família...", options=options)
        self.bot = bot

    async def callback(self, interaction: discord.Interaction) -> None:
        fam_id = self.values[0]
        cfg = _cfg(self.bot, interaction.guild_id)
        fam = cfg["families"].get(fam_id)
        if not fam:
            await interaction.response.edit_message(content="Família não encontrada (já removida).", embed=None, view=None)
            return

        embed = _build_family_detail_embed(interaction.guild, fam)
        detail_view = _FamilyDetailView(self.bot, interaction.guild_id, fam_id, interaction.user.id)
        await interaction.response.edit_message(embed=embed, view=detail_view)


class _ManageFamiliesView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, families: dict[str, Any]) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.add_item(_FamilySelect(bot, guild, families))


class _FamilyDetailView(discord.ui.View):
    """Menu de gerenciamento de uma família específica (aberto pelo admin)."""

    def __init__(self, bot: Any, guild_id: int, family_id: str, opener_id: int) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.guild_id = guild_id
        self.family_id = family_id
        self.opener_id = opener_id

    async def _refresh_detail(self, interaction: discord.Interaction, fam: dict[str, Any]) -> None:
        embed = _build_family_detail_embed(interaction.guild, fam)
        try:
            await interaction.edit_original_response(embed=embed, view=self)
        except discord.HTTPException:
            pass

    # -- Troca de Dono -------------------------------------------------

    @discord.ui.button(label="Trocar Dono", style=discord.ButtonStyle.primary, row=0)
    async def trocar_dono(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild_id)
        fam = cfg["families"].get(self.family_id)
        if not fam:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Trocar Dono da Família",
            description="Mencione o novo dono ou envie o ID dele no chat.",
            color=0x3498DB,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await self.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        guild = interaction.guild
        match = re.search(r"\d{15,20}", val)
        new_owner = guild.get_member(int(match.group())) if match else None
        if not new_owner:
            await interaction.followup.send("Usuário inválido ou não encontrado.", ephemeral=True)
            return

        for other_fam in cfg["families"].values():
            if other_fam.get("owner_id") == new_owner.id:
                await interaction.followup.send("Esse usuário já possui uma família.", ephemeral=True)
                return

        old_owner = guild.get_member(fam.get("owner_id"))
        role = guild.get_role(fam.get("role_id"))
        voice_channel = guild.get_channel(fam.get("voice_channel_id"))
        text_channel = guild.get_channel(fam.get("text_channel_id")) if fam.get("text_channel_id") else None

        if role and old_owner:
            try:
                await old_owner.remove_roles(role, reason="Troca de dono da família")
            except Exception:
                pass

        for channel in (voice_channel, text_channel):
            if channel and old_owner:
                try:
                    await channel.set_permissions(old_owner, overwrite=None, reason="Troca de dono da família")
                except Exception:
                    pass

        if role:
            try:
                await new_owner.add_roles(role, reason="Novo dono da família")
            except Exception:
                pass

        if voice_channel:
            try:
                await voice_channel.set_permissions(
                    new_owner, connect=True, view_channel=True, speak=True, reason="Novo dono da família"
                )
            except Exception:
                pass
        if text_channel:
            try:
                await text_channel.set_permissions(
                    new_owner, view_channel=True, send_messages=True, reason="Novo dono da família"
                )
            except Exception:
                pass

        fam["owner_id"] = new_owner.id
        _save(self.bot)

        await _log_action(
            guild,
            self.bot,
            f"🔁 Dono da família alterado — Antigo: {old_owner.mention if old_owner else '`N/A`'} | Novo: {new_owner.mention}",
        )
        await interaction.followup.send(f"Dono da família alterado para {new_owner.mention}.", ephemeral=True)
        await self._refresh_detail(interaction, fam)

    # -- Criação de Chat -------------------------------------------------

    @discord.ui.button(label="Criar Chat", style=discord.ButtonStyle.secondary, row=0)
    async def criar_chat(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild_id)
        fam = cfg["families"].get(self.family_id)
        if not fam:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return

        if fam.get("text_channel_id"):
            await interaction.response.send_message("Essa família já possui um chat de texto.", ephemeral=True)
            return

        if not fam.get("name"):
            fam["has_text_channel"] = True
            _save(self.bot)
            await interaction.response.send_message(
                "Essa família já tem permissão de chat de texto. "
                "Basta o dono da família definir um nome para família para o chat ser criado!",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        owner = guild.get_member(fam.get("owner_id"))
        role = guild.get_role(fam.get("role_id"))
        category = guild.get_channel(fam.get("category_id"))

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
        }
        if role:
            overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
        if owner:
            overwrites[owner] = discord.PermissionOverwrite(view_channel=True, send_messages=True)

        try:
            text_channel = await guild.create_text_channel(
                name=f"família-{fam['name']}",
                category=category if isinstance(category, discord.CategoryChannel) else None,
                overwrites=overwrites,
                reason="VIP Família — chat criado manualmente pelo admin",
            )
        except discord.Forbidden:
            await interaction.response.send_message("Não tenho permissão para criar canais.", ephemeral=True)
            return

        fam["text_channel_id"] = text_channel.id
        fam["has_text_channel"] = True
        _save(self.bot)

        await _log_action(
            guild,
            self.bot,
            f"💬 Chat da família criado — Dono: {owner.mention if owner else '`N/A`'} | Chat: {text_channel.mention}",
        )
        await interaction.response.send_message(f"Chat criado: {text_channel.mention}", ephemeral=True)
        await self._refresh_detail(interaction, fam)

    # -- Gestão de Membros -------------------------------------------------

    @discord.ui.button(label="Ver Membros", style=discord.ButtonStyle.secondary, row=0)
    async def ver_membros(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild_id)
        fam = cfg["families"].get(self.family_id)
        if not fam:
            await interaction.response.send_message("Família não encontrada.", ephemeral=True)
            return

        guild = interaction.guild
        role = guild.get_role(fam.get("role_id"))
        members = role.members if role else []

        if not members:
            await interaction.response.send_message("Nenhum membro nessa família.", ephemeral=True)
            return

        lines = [f"• {m.mention}" for m in members[:50]]
        embed = discord.Embed(
            title="Membros da Família",
            description="\n".join(lines),
            color=0x2ECC71,
        )
        embed.set_footer(text=f"Total: {len(members)} membro(s)")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # -- Exclusão -------------------------------------------------

    @discord.ui.button(label="Excluir Família", style=discord.ButtonStyle.danger, row=0)
    async def excluir_familia(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild_id)
        fam = cfg["families"].pop(self.family_id, None)
        if not fam:
            await interaction.response.edit_message(content="Família já havia sido removida.", embed=None, view=None)
            return
        _save(self.bot)
        await interaction.response.edit_message(content="Removendo família...", embed=None, view=None)
        await _delete_family(interaction.guild, self.bot, fam, reason=f"Removida manualmente por {interaction.user}")
        await interaction.edit_original_response(content="✅ Família removida com sucesso.", embed=None, view=None)


# ---------------------------------------------------------------------------
# Resetar Tudo (com confirmação)
# ---------------------------------------------------------------------------

class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        confirm_view = _ConfirmResetView(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_message(
            "⚠️ Isso vai **apagar todas as famílias** (cargos e canais) e resetar as configurações. Tem certeza?",
            view=confirm_view,
            ephemeral=True,
        )


class _ConfirmResetView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(timeout=60)
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    @discord.ui.button(label="Confirmar", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        await interaction.response.edit_message(content="Resetando...", view=None)

        guild = interaction.guild
        cfg = _cfg(self.bot, guild.id)
        for fam in list(cfg["families"].values()):
            await _delete_family(guild, self.bot, fam, reason="Resetar Tudo")

        for key, value in DEFAULTS.items():
            cfg[key] = value.copy() if isinstance(value, dict) else value
        _save(self.bot)

        await _refresh_panel(self.bot, guild, self.panel_message, self.owner_id)
        await interaction.edit_original_response(content="✅ Tudo foi resetado.", view=None)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(content="Operação cancelada.", view=None)


# ---------------------------------------------------------------------------
# Listener / background tasks
# ---------------------------------------------------------------------------

class FamilyListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        # (guild_id, member_id) -> (family_id, joined_at)
        self._active_sessions: dict[tuple[int, int], tuple[str, datetime]] = {}
        self.rank_update_loop.start()
        self.absence_check_loop.start()

    def cog_unload(self) -> None:
        self.rank_update_loop.cancel()
        self.absence_check_loop.cancel()
        # Flush das sessões de call ainda ativas para não perder tempo acumulado
        now = datetime.now(timezone.utc)
        for (guild_id, member_id), (fam_id, joined_at) in list(self._active_sessions.items()):
            cfg = _cfg(self.bot, guild_id)
            fam = cfg.get("families", {}).get(fam_id)
            if fam is not None:
                elapsed = (now - joined_at).total_seconds()
                if elapsed > 0:
                    call_seconds = fam.setdefault("call_seconds", {})
                    call_seconds[str(member_id)] = call_seconds.get(str(member_id), 0) + elapsed
                    _save(self.bot)
        self._active_sessions.clear()

    # -- Seed de sessões já ativas ao iniciar o bot -------------------------

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        now = datetime.now(timezone.utc)
        for guild in self.bot.guilds:
            cfg = _cfg(self.bot, guild.id)
            voice_to_family = {
                fam.get("voice_channel_id"): fam_id
                for fam_id, fam in cfg.get("families", {}).items()
            }
            for channel_id, fam_id in voice_to_family.items():
                if not channel_id:
                    continue
                channel = guild.get_channel(channel_id)
                if not isinstance(channel, discord.VoiceChannel):
                    continue
                for member in channel.members:
                    if member.bot:
                        continue
                    self._active_sessions[(guild.id, member.id)] = (fam_id, now)

    # -- Ranking automático, a cada 10 minutos -----------------------------

    @tasks.loop(minutes=10)
    async def rank_update_loop(self) -> None:
        for guild in self.bot.guilds:
            try:
                await self._update_rank(guild)
            except Exception:
                continue

    @rank_update_loop.before_loop
    async def before_rank_update(self) -> None:
        await self.bot.wait_until_ready()

    async def _update_rank(self, guild: discord.Guild) -> None:
        cfg = _cfg(self.bot, guild.id)
        channel_id = cfg.get("rank_channel_id")
        if not channel_id:
            return
        channel = guild.get_channel(channel_id)
        if not channel:
            return

        live_seconds = self._live_seconds_for_guild(guild.id)
        components = await _build_rank_components(self.bot, guild, cfg, live_seconds=live_seconds)
        message_id = cfg.get("rank_message_id")
        new_message_id = await _send_new_rank_message(self.bot, channel, message_id, components)

        if new_message_id != message_id:
            cfg["rank_message_id"] = new_message_id
            _save(self.bot)

    def _live_seconds_for_guild(self, guild_id: int) -> dict[str, dict[str, float]]:
        """Calcula, sem persistir, quantos segundos cada membro já acumulou na
        sessão de call ATUAL (ainda em andamento) — pra o rank refletir o tempo
        real até o momento da atualização, e não só o que já foi salvo quando
        a pessoa sair da call."""
        now = datetime.now(timezone.utc)
        live: dict[str, dict[str, float]] = {}
        for (g_id, member_id), (fam_id, joined_at) in self._active_sessions.items():
            if g_id != guild_id:
                continue
            elapsed = (now - joined_at).total_seconds()
            if elapsed <= 0:
                continue
            live.setdefault(fam_id, {})[str(member_id)] = elapsed
        return live

    # -- Limpeza automática por ausência ------------------------------------

    @tasks.loop(hours=1)
    async def absence_check_loop(self) -> None:
        for guild in self.bot.guilds:
            try:
                await self._check_absence(guild)
            except Exception:
                continue

    @absence_check_loop.before_loop
    async def before_absence_check(self) -> None:
        await self.bot.wait_until_ready()

    async def _check_absence(self, guild: discord.Guild) -> None:
        cfg = _cfg(self.bot, guild.id)
        absence_days = cfg.get("absence_days", 0)
        if not absence_days:
            return

        now = datetime.now(timezone.utc)
        to_delete = []
        for fam_id, fam in cfg.get("families", {}).items():
            last_activity = _parse_iso(fam.get("last_activity"))
            if last_activity is None:
                continue
            if now - last_activity >= timedelta(days=absence_days):
                to_delete.append(fam_id)

        for fam_id in to_delete:
            fam = cfg["families"].pop(fam_id, None)
            if fam:
                await _delete_family(guild, self.bot, fam, reason="Inatividade — tempo de ausência excedido")

        if to_delete:
            _save(self.bot)

    # -- Rastreamento de atividade e tempo de call --------------------------

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.bot:
            return
        if before.channel == after.channel:
            return

        guild = member.guild
        cfg = _cfg(self.bot, guild.id)
        families = cfg.get("families", {})
        voice_to_family = {
            fam.get("voice_channel_id"): fam_id
            for fam_id, fam in families.items()
            if fam.get("voice_channel_id")
        }

        session_key = (guild.id, member.id)
        now = datetime.now(timezone.utc)
        changed = False

        # Encerra a sessão caso o membro estivesse numa call de família
        active = self._active_sessions.pop(session_key, None)
        if active:
            fam_id, joined_at = active
            fam = families.get(fam_id)
            if fam is not None:
                elapsed = (now - joined_at).total_seconds()
                if elapsed > 0:
                    call_seconds = fam.setdefault("call_seconds", {})
                    call_seconds[str(member.id)] = call_seconds.get(str(member.id), 0) + elapsed
                    changed = True

        # Inicia nova sessão caso tenha entrado numa call de família
        if after.channel and after.channel.id in voice_to_family:
            fam_id = voice_to_family[after.channel.id]
            self._active_sessions[session_key] = (fam_id, now)
            fam = families.get(fam_id)
            if fam is not None:
                fam["last_activity"] = _now_iso()
                changed = True

        if changed:
            _save(self.bot)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(FamilyListener(bot))