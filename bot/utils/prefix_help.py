from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord
from discord.ext import commands

from bot import constants

if TYPE_CHECKING:
    from bot.bot import OrionBot

HELP_CATEGORY_ORDER: tuple[str, ...] = (
    "Principal",
    "Administração",
    "Moderação",
    "Usuário",
    "Tempo em call",
    "Ranking",
    "VIP",
    "VIP Família",
    "Primeira Dama",
    "Música",
    "Outros",
)

MODULE_CATEGORY_RULES: tuple[tuple[str, str], ...] = (
    ("bot.exts.moderation.config_diversao", "Usuário"),
    ("bot.exts.backend", "Principal"),
    ("bot.exts.vd", "Primeira Dama"),
    ("bot.exts.vdd", "Primeira Dama"),
    ("bot.exts.vip", "VIP Família"),
    ("bot.exts.vipp", "VIP"),
    ("bot.exts.vendervip", "VIP"),
    ("bot.exts.supervision", "VIP"),
    ("bot.exts.Ranking MovCall", "Tempo em call"),
    ("bot.exts.Ranking MovChat", "Ranking"),
    ("bot.exts.moderation", "Moderação"),
    ("bot.exts.filtering", "Principal"),
    ("bot.exts.info", "Principal"),
    ("bot.exts.utils", "Principal"),
    ("bot.exts.help_channels", "Administração"),
    ("bot.exts.recruitment", "Administração"),
    ("bot.exts.mwelcome", "Usuário"),
    ("bot.exts.fun", "Usuário"),
    ("bot.exts.aparencia", "Administração"),
)

COMMAND_CATEGORY_OVERRIDES: dict[str, str] = {
    "ajuda": "Usuário",
    "help": "Usuário",
    "comandos": "Usuário",
    "afk": "Usuário",
    "avatar": "Usuário",
    "banner": "Usuário",
    "casar": "Usuário",
    "divorce": "Usuário",
    "userinfo": "Usuário",
    "serverinfo": "Usuário",
    "ping": "Usuário",
    "duck": "Usuário",
    "color": "Usuário",
    "invitediv": "Usuário",
    "rankdiv": "Usuário",
    "rank": "Ranking",
    "leaderboard": "Ranking",
    "msg": "Ranking",
    "tempocall": "Tempo em call",
    "menu": "Principal",
    "perm": "Principal",
    "unperm": "Principal",
    "gravar": "Principal",
    "stop": "Principal",
    "resetcall": "Principal",
    "registrar": "Principal",
    "registros": "Principal",
    "registrador": "Principal",
    "embed": "Administração",
    "container": "Administração",
    "logs": "Administração",
    "limpeza": "Moderação",
    "reloadext": "Administração",
    "pd": "Primeira Dama",
    "listapd": "Primeira Dama",
    "pdo": "Primeira Dama",
    "listapdo": "Primeira Dama",
    "vipf": "VIP Família",
    "addvipf": "VIP Família",
    "rmvipf": "VIP Família",
}

DISCORD_LOGO_URL = "https://cdn.discordapp.com/embed/avatars/0.png"

# Cor padrão usada caso nenhuma outra fonte de cor esteja disponível.
DEFAULT_EMBED_COLOUR = discord.Colour.blurple()


def resolve_embed_color(bot: "OrionBot", guild: discord.Guild | None = None) -> discord.Colour:
    """Resolve a cor a ser usada nos embeds de ajuda.

    Ordem de prioridade:
    1. Cor do cargo mais alto do bot no servidor (se houver e não for a cor padrão/preta).
    2. Uma constante de cor definida em bot.constants (ex: EMBED_COLOUR, Colours.default, etc).
    3. Cor padrão (blurple) como último recurso.
    """
    # 1. Tenta usar a cor do bot no servidor (cor do cargo mais alto colorido)
    if guild is not None:
        me = guild.me
        if me is not None:
            member_colour = me.colour
            if member_colour != discord.Colour.default():
                return member_colour

    # 2. Tenta usar uma constante definida em bot.constants
    for attr_name in ("EMBED_COLOUR", "EMBED_COLOR", "DEFAULT_EMBED_COLOUR", "DEFAULT_EMBED_COLOR"):
        value = getattr(constants, attr_name, None)
        if value is not None:
            if isinstance(value, discord.Colour):
                return value
            if isinstance(value, int):
                return discord.Colour(value)

    colours_cls = getattr(constants, "Colours", None)
    if colours_cls is not None:
        for attr_name in ("default", "main", "embed", "blurple"):
            value = getattr(colours_cls, attr_name, None)
            if value is not None:
                if isinstance(value, discord.Colour):
                    return value
                if isinstance(value, int):
                    return discord.Colour(value)

    # 3. Fallback final
    return DEFAULT_EMBED_COLOUR


def _category_from_module(module: str | None) -> str | None:
    if not module:
        return None
    for prefix, category in sorted(MODULE_CATEGORY_RULES, key=lambda item: len(item[0]), reverse=True):
        if module.startswith(prefix):
            return category
    return None


def _category_from_command(cmd: commands.Command[Any, ..., Any]) -> str:
    override = COMMAND_CATEGORY_OVERRIDES.get(cmd.qualified_name.split()[0])
    if override is None:
        override = COMMAND_CATEGORY_OVERRIDES.get(cmd.name)
    if override:
        return override

    extras = getattr(cmd, "extras", None) or {}
    extra_category = extras.get("help_category")
    if isinstance(extra_category, str) and extra_category.strip():
        return extra_category.strip()

    callback = getattr(cmd, "callback", None)
    callback_category = getattr(callback, "__help_category__", None)
    if isinstance(callback_category, str) and callback_category.strip():
        return callback_category.strip()

    cog = cmd.cog
    if cog is not None:
        cog_category = getattr(cog, "help_category", None)
        if isinstance(cog_category, str) and cog_category.strip():
            return cog_category.strip()

        module_category = _category_from_module(cog.__class__.__module__)
        if module_category:
            return module_category

    return "Outros"


def _iter_prefix_commands(bot: commands.Bot) -> list[commands.Command[Any, ..., Any]]:
    collected: list[commands.Command[Any, ..., Any]] = []
    seen: set[str] = set()

    for cmd in sorted(bot.walk_commands(), key=lambda item: (item.name, item.cog.__class__.__module__ if item.cog else "")):
        if cmd.hidden or not cmd.enabled:
            continue
        if cmd.name in seen:
            continue
        seen.add(cmd.name)
        collected.append(cmd)

    return collected


def collect_commands_by_category(bot: commands.Bot) -> dict[str, list[str]]:
    grouped: dict[str, set[str]] = {category: set() for category in HELP_CATEGORY_ORDER}

    for cmd in _iter_prefix_commands(bot):
        category = _category_from_command(cmd)
        if category not in grouped:
            grouped[category] = set()
        grouped[category].add(cmd.name)

    return {
        category: sorted(names)
        for category, names in grouped.items()
        if names
    }


def _format_command_list(names: list[str]) -> str:
    return ", ".join(f"`{name}`" for name in names)


def _chunk_command_list(names: list[str], max_len: int = 1000) -> list[str]:
    if not names:
        return []

    chunks: list[str] = []
    current: list[str] = []

    for name in names:
        candidate = _format_command_list(current + [name])
        if current and len(candidate) > max_len:
            chunks.append(_format_command_list(current))
            current = [name]
        else:
            current.append(name)

    if current:
        chunks.append(_format_command_list(current))
    return chunks


def _build_intro(bot: "OrionBot") -> str:
    bot_name = bot.user.display_name if bot.user else "OrionBot"
    return (
        f"O comando **menu** na categoria principal, armazena vários sistemas e "
        f"configurações do **{bot_name}**! Com ele, você irá conseguir configurar a "
        f"maior parte dos comandos e também personalizar seu bot!"
    )


def build_help_embeds(bot: "OrionBot", guild: discord.Guild | None = None) -> list[discord.Embed]:
    embed_color = resolve_embed_color(bot, guild)
    grouped = collect_commands_by_category(bot)
    if not grouped:
        embed = discord.Embed(
            title="Lista de comandos",
            description="Nenhum comando de prefixo encontrado.",
            colour=embed_color,
        )
        embed.set_thumbnail(url=DISCORD_LOGO_URL)
        return [embed]

    intro = _build_intro(bot)
    embeds: list[discord.Embed] = []
    current = discord.Embed(title="Lista de comandos", description=intro, colour=embed_color)
    current.set_thumbnail(url=DISCORD_LOGO_URL)

    for category in HELP_CATEGORY_ORDER:
        names = grouped.get(category)
        if not names:
            continue

        chunks = _chunk_command_list(names)
        for index, chunk in enumerate(chunks):
            field_name = f"• {category}" if len(chunks) == 1 else f"• {category} ({index + 1}/{len(chunks)})"
            if len(current.fields) >= 25:
                embeds.append(current)
                current = discord.Embed(title="Lista de comandos (continuação)", colour=embed_color)
                current.set_thumbnail(url=DISCORD_LOGO_URL)

            current.add_field(name=field_name, value=chunk, inline=False)

    if current.fields or current.description:
        embeds.append(current)

    total = sum(len(names) for names in grouped.values())
    if embeds:
        embeds[-1].set_footer(text=f"{total} comando(s) de prefixo • Use o prefixo do servidor antes do nome")

    return embeds