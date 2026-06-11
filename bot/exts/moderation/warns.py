from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from bot.bot import OrionBot
from bot.embed import make_embed
from bot.exts.moderation.infractions import add_infraction, clear_infractions, list_infractions


class Warns(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.hybrid_group(
        name="warn",
        fallback="add",
        invoke_without_command=True,
        description="Gerencia advertencias de membros.",
    )
    @app_commands.default_permissions(moderate_members=True)
    @commands.has_permissions(moderate_members=True)
    @commands.guild_only()
    async def warn(
        self,
        ctx: commands.Context[OrionBot],
        member: discord.Member,
        *,
        reason: str = "Sem motivo informado.",
    ) -> None:
        if ctx.guild is None:
            return
        add_infraction(self.bot, ctx.guild.id, member.id, ctx.author.id, reason)
        total = len(list_infractions(self.bot, ctx.guild.id, member.id))
        embed = make_embed(
            self.bot,
            ctx.guild,
            title="Advertencia aplicada",
            description=f"{member.mention} recebeu uma advertencia.",
        )
        embed.add_field(name="Motivo", value=reason, inline=False)
        embed.add_field(name="Total", value=str(total), inline=True)
        await ctx.send(embed=embed)

    @warn.command(name="list", description="Lista advertencias de um membro.")
    @app_commands.default_permissions(moderate_members=True)
    @commands.has_permissions(moderate_members=True)
    async def warn_list(self, ctx: commands.Context[OrionBot], member: discord.Member) -> None:
        if ctx.guild is None:
            return
        records = list_infractions(self.bot, ctx.guild.id, member.id)
        embed = make_embed(
            self.bot,
            ctx.guild,
            title=f"Advertencias de {member.display_name}",
            description=f"Total: {len(records)}",
        )
        for index, record in enumerate(records[-10:], start=1):
            embed.add_field(
                name=f"#{index} - {record.get('created_at', 'sem data')}",
                value=record.get("reason", "Sem motivo"),
                inline=False,
            )
        await ctx.send(embed=embed)

    @warn.command(name="clear", description="Limpa advertencias de um membro.")
    @app_commands.default_permissions(moderate_members=True)
    @commands.has_permissions(moderate_members=True)
    async def warn_clear(self, ctx: commands.Context[OrionBot], member: discord.Member) -> None:
        if ctx.guild is None:
            return
        removed = clear_infractions(self.bot, ctx.guild.id, member.id)
        await ctx.send(f"{removed} advertencia(s) removida(s) de {member.mention}.")


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(Warns(bot))
