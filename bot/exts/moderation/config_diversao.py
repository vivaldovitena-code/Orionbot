"""
config_diversao.py - Comandos Diversos (OrionBot)

Comandos (prefixo, sem slash), sem painel visual de configuracao:
  - !afk [motivo]        -> define o teu status como ausente
  - !avatar [user]       -> mostra o avatar de um usuario
  - !banner [user]       -> mostra o banner de um usuario
  - !casar <user>        -> pede alguem em casamento
  - !divorce             -> inicia o divorcio do teu conjuge atual
  - !userinfo [user]     -> mostra informacoes de um usuario
  - !say <texto>         -> o bot envia o texto no canal
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

import discord
from discord.ext import commands

SECTION = "config_diversao"

DEFAULTS: dict[str, Any] = {
    "afk":         {},   # { "user_id": {"motivo": str, "desde": int} }
    "casamentos":  {},   # { "user_id": {"conjuge_id": int, "desde": int} }
}

_COR_AFK   = 0xEB459E
_COR_ROSA  = 0xEB459E
_COR_VERDE = 0x248046
_COR_VERMELHA = 0xED4245

_DIAS_SEMANA = [
    "segunda-feira", "terca-feira", "quarta-feira", "quinta-feira",
    "sexta-feira", "sabado", "domingo",
]
_MESES = [
    "janeiro", "fevereiro", "marco", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
]


# ---------------------------------------------------------------------------
# Helpers de config
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = copy.deepcopy(value)
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _agora() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def _data_completa_pt(ts: int) -> str:
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    dia_semana = _DIAS_SEMANA[dt.weekday()]
    mes = _MESES[dt.month - 1]
    return f"{dia_semana}, {dt.day} de {mes} de {dt.year} as {dt.strftime('%H:%M')} (<t:{ts}:R>)"


def _footer_padrao(embed: discord.Embed, guild: discord.Guild) -> None:
    icon = guild.icon.url if guild.icon else None
    embed.set_footer(text=guild.name, icon_url=icon or discord.Embed.Empty)
    embed.timestamp = datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------

class DiversaoListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    # =======================================================================
    # !afk [motivo]
    # =======================================================================
    @commands.command(name="afk")
    @commands.guild_only()
    async def cmd_afk(self, ctx: commands.Context, *, motivo: str = "AFK") -> None:
        cfg = _cfg(self.bot, ctx.guild.id)
        cfg.setdefault("afk", {})[str(ctx.author.id)] = {"motivo": motivo, "desde": _agora()}
        _save(self.bot)

        embed = discord.Embed(
            title=f"[AFK] {ctx.author.display_name}",
            description=(
                "**Estado ausente estabelecido.**\n"
                f"**Motivo:** {motivo}\n\n"
                "Avisarei a quienes te mencionan. >w<"
            ),
            color=_COR_AFK,
        )
        embed.set_thumbnail(url=ctx.author.display_avatar.url)
        await ctx.reply(embed=embed)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        cfg = _cfg(self.bot, message.guild.id)
        afk_db = cfg.get("afk", {})

        # O proprio autor mandou uma mensagem -> remove o AFK dele, exceto se
        # for justamente o comando !afk (para nao remover na mesma hora que define).
        if str(message.author.id) in afk_db and not message.content.strip().lower().startswith(("!afk",)):
            afk_db.pop(str(message.author.id), None)
            _save(self.bot)
            try:
                aviso = await message.channel.send(
                    embed=discord.Embed(
                        description=f"\U0001f44b Bem-vindo(a) de volta, {message.author.mention}! O teu status AFK foi removido.",
                        color=_COR_VERDE,
                    )
                )
                await aviso.delete(delay=6)
            except Exception:
                pass

        # Mencionou alguem que esta AFK -> avisa
        if message.mentions:
            for user in message.mentions:
                dados = afk_db.get(str(user.id))
                if dados:
                    try:
                        await message.channel.send(
                            embed=discord.Embed(
                                description=(
                                    f"\U0001f4a4 {user.mention} esta AFK: **{dados.get('motivo', 'AFK')}** "
                                    f"(<t:{dados.get('desde', _agora())}:R>)"
                                ),
                                color=_COR_AFK,
                            )
                        )
                    except Exception:
                        pass

    # =======================================================================
    # !avatar [user]
    # =======================================================================
    @commands.command(name="avatar")
    @commands.guild_only()
    async def cmd_avatar(self, ctx: commands.Context, user: discord.Member | None = None) -> None:
        alvo = user or ctx.author
        embed = discord.Embed(title=f"Avatar de {alvo.display_name}", color=_COR_ROSA)
        embed.set_image(url=alvo.display_avatar.url)
        _footer_padrao(embed, ctx.guild)
        await ctx.reply(embed=embed)

    # =======================================================================
    # !banner [user]
    # =======================================================================
    @commands.command(name="banner")
    @commands.guild_only()
    async def cmd_banner(self, ctx: commands.Context, user: discord.Member | None = None) -> None:
        alvo = user or ctx.author
        try:
            usuario_completo = await self.bot.fetch_user(alvo.id)
        except discord.HTTPException:
            await ctx.reply("Nao foi possivel obter as informacoes deste usuario.")
            return

        if not usuario_completo.banner:
            await ctx.reply(f"{alvo.mention} nao possui um banner definido.")
            return

        embed = discord.Embed(title=f"Banner de {alvo.display_name}", color=_COR_ROSA)
        embed.set_image(url=usuario_completo.banner.url)
        _footer_padrao(embed, ctx.guild)
        await ctx.reply(embed=embed)

    # =======================================================================
    # !casar <user>
    # =======================================================================
    @commands.command(name="casar")
    @commands.guild_only()
    async def cmd_casar(self, ctx: commands.Context, user: discord.Member) -> None:
        guild = ctx.guild

        if user.id == ctx.author.id:
            await ctx.reply("Nao e possivel pedir a si mesmo em casamento.")
            return
        if user.bot:
            await ctx.reply("Nao e possivel casar com um bot.")
            return

        cfg = _cfg(self.bot, guild.id)
        casamentos = cfg.setdefault("casamentos", {})

        if str(ctx.author.id) in casamentos:
            await ctx.reply("Voce ja esta casado(a). Use `!divorce` primeiro.")
            return
        if str(user.id) in casamentos:
            await ctx.reply(f"{user.mention} ja esta casado(a) com outra pessoa.")
            return

        embed = discord.Embed(
            title="\U0001f48d Pedido de Casamento!",
            description=(
                f"{ctx.author.mention} esta pedindo {user.mention} em casamento!\n\n"
                f"{user.mention}, voce aceita se casar?"
            ),
            color=_COR_ROSA,
        )
        embed.set_thumbnail(url=ctx.author.display_avatar.url)
        _footer_padrao(embed, guild)
        embed.set_footer(text="Voce tem 60 segundos para responder", icon_url=ctx.author.display_avatar.url)

        view = _CasamentoView(self.bot, ctx.author, user)
        msg = await ctx.reply(embed=embed, view=view)
        view.mensagem = msg

    # =======================================================================
    # !divorce
    # =======================================================================
    @commands.command(name="divorce")
    @commands.guild_only()
    async def cmd_divorce(self, ctx: commands.Context) -> None:
        guild = ctx.guild
        cfg = _cfg(self.bot, guild.id)
        casamentos = cfg.setdefault("casamentos", {})

        dados = casamentos.get(str(ctx.author.id))
        if dados is None:
            await ctx.reply("Voce nao esta casado(a) no momento.")
            return

        conjuge = guild.get_member(dados["conjuge_id"])
        conjuge_mention = conjuge.mention if conjuge else f"<@{dados['conjuge_id']}>"

        embed = discord.Embed(
            title="\U0001f494 Confirmacao de Divorcio",
            description=f"Voce tem certeza que deseja se divorciar de {conjuge_mention}?",
            color=_COR_VERMELHA,
        )
        embed.add_field(name="Tempo de casamento", value=f"<t:{dados['desde']}:R>", inline=False)
        embed.add_field(name="\u200b", value="Esta acao nao pode ser desfeita!", inline=False)
        if conjuge:
            embed.set_thumbnail(url=conjuge.display_avatar.url)
        embed.set_footer(text="Voce tem 30 segundos para confirmar", icon_url=ctx.author.display_avatar.url)
        embed.timestamp = datetime.now(timezone.utc)

        view = _DivorcioView(self.bot, ctx.author, dados["conjuge_id"], dados["desde"])
        msg = await ctx.reply(embed=embed, view=view)
        view.mensagem = msg

    # =======================================================================
    # !userinfo [user]
    # =======================================================================
    @commands.command(name="userinfo")
    @commands.guild_only()
    async def cmd_userinfo(self, ctx: commands.Context, user: discord.Member | None = None) -> None:
        alvo = user or ctx.author
        guild = ctx.guild

        embed = discord.Embed(color=_COR_ROSA)
        embed.set_author(name=alvo.display_name, icon_url=alvo.display_avatar.url)
        embed.set_thumbnail(url=alvo.display_avatar.url)

        embed.add_field(name="Usuario", value=f"{alvo.mention} (`{alvo.id}`)", inline=False)
        embed.add_field(
            name="Conta criada em",
            value=_data_completa_pt(int(alvo.created_at.timestamp())),
            inline=False,
        )
        if alvo.joined_at:
            embed.add_field(
                name="Entrou no servidor em",
                value=_data_completa_pt(int(alvo.joined_at.timestamp())),
                inline=False,
            )

        _footer_padrao(embed, guild)
        await ctx.reply(embed=embed)

    # =======================================================================
    # !say <texto>
    # =======================================================================
    @commands.command(name="say")
    @commands.guild_only()
    @commands.has_permissions(manage_messages=True)
    async def cmd_say(self, ctx: commands.Context, *, texto: str) -> None:
        try:
            await ctx.message.delete()
        except Exception:
            pass
        await ctx.channel.send(texto)


# ---------------------------------------------------------------------------
# Views: Casamento
# ---------------------------------------------------------------------------

class _CasamentoView(discord.ui.View):
    def __init__(self, bot: Any, autor: discord.Member, alvo: discord.Member):
        super().__init__(timeout=60)
        self.bot = bot
        self.autor = autor
        self.alvo = alvo
        self.mensagem: discord.Message | None = None

    async def interaction_check(self, i: discord.Interaction) -> bool:
        if i.user.id == self.alvo.id:
            return True
        await i.response.send_message("Este pedido nao e para voce.", ephemeral=True)
        return False

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True
        if self.mensagem:
            try:
                await self.mensagem.edit(
                    embed=discord.Embed(description="O pedido de casamento expirou.", color=_COR_VERMELHA),
                    view=self,
                )
            except Exception:
                pass

    @discord.ui.button(label="Aceitar", style=discord.ButtonStyle.success, emoji="\U0001f49a")
    async def aceitar(self, i: discord.Interaction, b: discord.ui.Button):
        guild = i.guild
        cfg = _cfg(self.bot, guild.id)
        casamentos = cfg.setdefault("casamentos", {})

        if str(self.autor.id) in casamentos or str(self.alvo.id) in casamentos:
            await i.response.edit_message(
                embed=discord.Embed(description="Um dos dois ja esta casado(a) com outra pessoa.", color=_COR_VERMELHA),
                view=None,
            )
            return

        desde = _agora()
        casamentos[str(self.autor.id)] = {"conjuge_id": self.alvo.id, "desde": desde}
        casamentos[str(self.alvo.id)] = {"conjuge_id": self.autor.id, "desde": desde}
        _save(self.bot)

        embed = discord.Embed(
            title="\U0001f48d Casamento Realizado!",
            description=f"{self.autor.mention} e {self.alvo.mention} agora estao casados!",
            color=_COR_VERDE,
        )
        embed.timestamp = datetime.now(timezone.utc)
        for item in self.children:
            item.disabled = True
        await i.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Recusar", style=discord.ButtonStyle.danger, emoji="\U0001f494")
    async def recusar(self, i: discord.Interaction, b: discord.ui.Button):
        embed = discord.Embed(
            description=f"{self.alvo.mention} recusou o pedido de casamento.",
            color=_COR_VERMELHA,
        )
        for item in self.children:
            item.disabled = True
        await i.response.edit_message(embed=embed, view=self)


# ---------------------------------------------------------------------------
# Views: Divorcio
# ---------------------------------------------------------------------------

class _DivorcioView(discord.ui.View):
    def __init__(self, bot: Any, autor: discord.Member, conjuge_id: int, desde: int):
        super().__init__(timeout=30)
        self.bot = bot
        self.autor = autor
        self.conjuge_id = conjuge_id
        self.desde = desde
        self.mensagem: discord.Message | None = None

    async def interaction_check(self, i: discord.Interaction) -> bool:
        if i.user.id == self.autor.id:
            return True
        await i.response.send_message("Apenas quem pediu o divorcio pode confirmar.", ephemeral=True)
        return False

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True
        if self.mensagem:
            try:
                await self.mensagem.edit(
                    embed=discord.Embed(description="O pedido de divorcio expirou.", color=_COR_VERMELHA),
                    view=self,
                )
            except Exception:
                pass

    @discord.ui.button(label="Confirmar Divorcio", style=discord.ButtonStyle.danger)
    async def confirmar(self, i: discord.Interaction, b: discord.ui.Button):
        guild = i.guild
        cfg = _cfg(self.bot, guild.id)
        casamentos = cfg.setdefault("casamentos", {})
        casamentos.pop(str(self.autor.id), None)
        casamentos.pop(str(self.conjuge_id), None)
        _save(self.bot)

        conjuge = guild.get_member(self.conjuge_id)
        conjuge_mention = conjuge.mention if conjuge else f"<@{self.conjuge_id}>"

        embed = discord.Embed(
            title="\U0001f494 Divorcio Realizado",
            description=(
                f"{self.autor.mention} e {conjuge_mention} agora estao divorciados.\n\n"
                "Que ambos encontrem a felicidade novamente!"
            ),
            color=_COR_VERMELHA,
        )
        embed.add_field(name="Duracao do casamento", value=f"<t:{self.desde}:R>", inline=False)
        embed.timestamp = datetime.now(timezone.utc)
        for item in self.children:
            item.disabled = True
        await i.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancelar(self, i: discord.Interaction, b: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        await i.response.edit_message(
            embed=discord.Embed(description="Divorcio cancelado.", color=_COR_VERDE), view=self
        )


# ---------------------------------------------------------------------------
# Painel (este modulo nao possui configuracoes ajustaveis)
# ---------------------------------------------------------------------------
async def build_panel(guild: discord.Guild, bot: Any, config: dict[str, Any]) -> discord.Embed:
    """
    Modulo 'Diversao' nao possui opcoes de configuracao - apenas comandos
    de prefixo (!afk, !avatar, !banner, !casar, !divorce, !userinfo, !say)
    que funcionam automaticamente sem necessidade de setup.

    Esta funcao existe apenas para satisfazer o discovery de paineis do
    menu.py (bot/exts/backend/menu.py), que espera build_panel(guild, bot, config)
    em todo modulo dentro de bot/exts/moderation/.
    """
    embed = discord.Embed(
        title="\U0001f3ae Diversao",
        description=(
            "Este modulo nao possui um painel de configuracao.\n\n"
            "**Comandos disponiveis:**\n"
            "`!afk [motivo]` - define o teu status como ausente\n"
            "`!avatar [user]` - mostra o avatar de um usuario\n"
            "`!banner [user]` - mostra o banner de um usuario\n"
            "`!casar <user>` - pede alguem em casamento\n"
            "`!divorce` - inicia o divorcio do teu conjuge atual\n"
            "`!userinfo [user]` - mostra informacoes de um usuario\n"
            "`!say <texto>` - o bot envia o texto no canal"
        ),
        color=_COR_ROSA,
    )
    _footer_padrao(embed, guild)
    return embed


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
async def setup(bot: Any) -> None:
    await bot.add_cog(DiversaoListener(bot))