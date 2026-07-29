"""
config_cargo_canal.py - Sistema de Adicionar Cargo / Cargo por Canal (OrionBot)

Comandos (todos via prefixo, sempre ativos - sem toggle de ativar/desativar):
  !addrole <@membro> <cargo>        - adiciona um cargo a um membro
  !unrole <@membro> <cargo>         - remove um cargo de um membro
  !cargocall [#call] <cargo>        - adiciona um cargo a todos os membros de uma call
  !uncargocall [#call] <cargo>      - remove um cargo de todos os membros de uma call
  !roleall <cargo>                  - adiciona um cargo a TODOS os membros do servidor
  !unroleall <cargo>                - remove um cargo de TODOS os membros do servidor

Permissao: administradores sempre podem usar. Alem disso, cargos e usuarios
especificos podem ser autorizados via painel (build_panel/ConfigView).

IMPORTANTE: !roleall/!unroleall precisam do cache de membros do servidor
(Server Members Intent) habilitado no bot para funcionar corretamente.
"""
from __future__ import annotations

import asyncio
import copy
from typing import Any, Optional

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Cargo por Canal",
    "description": "Comandos para adicionar/remover cargos em membros, calls e no servidor todo.",
}

SECTION = "config_cargo_canal"
TITLE = "Sistema de Cargo/Canal"
DESCRIPTION = (
    "Comandos para adicionar/remover cargos de membros individuais, de todos os "
    "membros de uma call de voz, ou de todos os membros do servidor."
)

DEFAULTS: dict[str, Any] = {
    "allowed_roles": [],   # list[int] - podem usar os comandos deste modulo
    "allowed_users": [],   # list[int] - idem, por usuario especifico
}

_COR_PAINEL = 0xFFFFFF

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


def _tem_permissao(member: discord.Member, cfg: dict[str, Any]) -> bool:
    """Admins sempre tem permissao. Outros precisam estar na lista de cargos ou usuarios."""
    if member.guild_permissions.administrator:
        return True
    if member.id in cfg.get("allowed_users", []):
        return True
    permitidos = cfg.get("allowed_roles", [])
    return any(r.id in permitidos for r in member.roles)


def _fmt_cargos(guild: discord.Guild, cargos: list[int]) -> str:
    if not cargos:
        return "Nenhum (apenas administradores podem usar)."
    mentions = []
    for rid in cargos:
        r = guild.get_role(rid)
        mentions.append(r.mention if r else f"Cargo removido (`{rid}`)")
    return ", ".join(mentions)


def _fmt_usuarios(usuarios: list[int]) -> str:
    if not usuarios:
        return "Nenhum."
    return ", ".join(f"<@{uid}>" for uid in usuarios)


def _parse_role_text(guild: discord.Guild, text: str) -> Optional[discord.Role]:
    raw = text.strip().lstrip("<@&").rstrip(">")
    try:
        role = guild.get_role(int(raw))
        if role:
            return role
    except (ValueError, AttributeError):
        pass
    return discord.utils.get(guild.roles, name=text.strip())


def _info_embed(text: str, *, title: str | None = None, color: int = _COR_PAINEL) -> discord.Embed:
    embed = discord.Embed(description=text, color=color)
    if title:
        embed.title = title
    return embed


# ---------------------------------------------------------------------------
# Painel — build_panel (alias de compatibilidade com o OrionBot)
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg = _cfg(bot, guild.id)

    embed = discord.Embed(title=TITLE, color=_COR_PAINEL)
    embed.add_field(
        name="Cargos Permitidos",
        value=_fmt_cargos(guild, cfg.get("allowed_roles", [])),
        inline=False,
    )
    embed.add_field(
        name="Usuarios Permitidos",
        value=_fmt_usuarios(cfg.get("allowed_users", [])),
        inline=False,
    )
    embed.add_field(
        name="Observacoes",
        value=(
            "Este modulo esta **sempre ativo** (nao pode ser desativado).\n\n"
            "**Comandos disponiveis:**\n"
            "`!addrole @membro cargo` - adiciona um cargo a um membro\n"
            "`!unrole @membro cargo` - remove um cargo de um membro\n"
            "`!cargocall #call cargo` - adiciona um cargo a todos os membros de uma call\n"
            "`!uncargocall #call cargo` - remove um cargo de todos os membros de uma call\n"
            "`!roleall cargo` - adiciona um cargo a TODOS os membros do servidor\n"
            "`!unroleall cargo` - remove um cargo de TODOS os membros do servidor\n\n"
            "Administradores sempre tem permissao para usar estes comandos, "
            "independente da lista de cargos/usuarios permitidos."
        ),
        inline=False,
    )

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
        embed.set_footer(text=f"{guild.name}  |  ID: {guild.id}", icon_url=guild.icon.url)
    else:
        embed.set_footer(text=f"{guild.name}  |  ID: {guild.id}")

    view = ConfigView(bot, owner_id or 0, guild_id=guild.id)
    return embed, view


class ConfigView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, *, guild_id: int | None = None) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild_id = guild_id

        # SEM botao de Ativar/Desativar - o modulo fica sempre ativo.
        self.add_item(_CargosPermitidosButton())
        self.add_item(_UsuariosPermitidosButton())
        self.add_item(_ResetButton())

    def _perm_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id


class _CargosPermitidosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Cargos Permitidos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        panel_message = interaction.message
        instrucoes = _info_embed(
            "Mencione um ou mais **cargos** que poderao usar os comandos deste modulo.\n\n"
            "Para remover um cargo da lista, escreva:\n`remover @cargo`\n\n"
            "**Exemplo para adicionar:**\n`@Moderador @Admin`\n\n"
            "Voce tem **30 segundos** para responder.",
            title="Cargos Permitidos",
        )
        await interaction.response.send_message(embed=instrucoes, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await v.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            return
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        cfg = _cfg(v.bot, interaction.guild_id)
        permitidos: list[int] = cfg.setdefault("allowed_roles", [])
        parts = msg.content.strip().split()

        if parts and parts[0].lower() == "remover":
            to_remove = [r.id for r in msg.role_mentions]
            cfg["allowed_roles"] = [rid for rid in permitidos if rid not in to_remove]
        else:
            for role in msg.role_mentions:
                if role.id not in permitidos:
                    permitidos.append(role.id)

        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await panel_message.edit(embed=embed, view=nv)


class _UsuariosPermitidosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Usuarios Permitidos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        panel_message = interaction.message
        instrucoes = _info_embed(
            "Mencione um ou mais **usuarios** que poderao usar os comandos deste modulo.\n\n"
            "Para remover um usuario da lista, escreva:\n`remover @usuario`\n\n"
            "**Exemplo para adicionar:**\n`@fulano @ciclano`\n\n"
            "Voce tem **30 segundos** para responder.",
            title="Usuarios Permitidos",
        )
        await interaction.response.send_message(embed=instrucoes, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await v.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            return
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        cfg = _cfg(v.bot, interaction.guild_id)
        permitidos: list[int] = cfg.setdefault("allowed_users", [])
        parts = msg.content.strip().split()

        if parts and parts[0].lower() == "remover":
            to_remove = [u.id for u in msg.mentions]
            cfg["allowed_users"] = [uid for uid in permitidos if uid not in to_remove]
        else:
            for user in msg.mentions:
                if user.id not in permitidos:
                    permitidos.append(user.id)

        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await panel_message.edit(embed=embed, view=nv)


class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(v.bot, interaction.guild_id)
        for key, value in DEFAULTS.items():
            cfg[key] = copy.deepcopy(value)
        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await interaction.message.edit(embed=embed, view=nv)


# ---------------------------------------------------------------------------
# View: Seletor de canal de voz (fluxo interativo quando o canal nao e' informado)
# ---------------------------------------------------------------------------

class _VoiceChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, parent_view: "_VoiceChannelSelectView") -> None:
        super().__init__(
            placeholder="Selecione um canal de voz...",
            channel_types=[discord.ChannelType.voice],
        )
        self.parent_view = parent_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.parent_view.owner_id:
            await interaction.response.send_message("Voce nao pode interagir com isso.", ephemeral=True)
            return
        self.parent_view.canal_selecionado = self.values[0]
        await interaction.response.defer()
        self.parent_view.stop()


class _VoiceChannelSelectView(discord.ui.View):
    def __init__(self, owner_id: int) -> None:
        super().__init__(timeout=60)
        self.owner_id = owner_id
        self.canal_selecionado: discord.VoiceChannel | None = None
        self.add_item(_VoiceChannelSelect(self))


# ---------------------------------------------------------------------------
# Cog — comandos
# ---------------------------------------------------------------------------

class CargoCanalCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    def _checar_permissao(self, ctx: commands.Context) -> bool:
        cfg = _cfg(self.bot, ctx.guild.id)
        return _tem_permissao(ctx.author, cfg)

    async def _sem_permissao(self, ctx: commands.Context) -> None:
        await ctx.send(f"{ctx.author.mention}, voce nao tem permissao para usar este comando.")

    # ── !addrole / !unrole ─────────────────────────────────────────────

    @commands.command(name="addrole")
    async def addrole_cmd(self, ctx: commands.Context, membro: discord.Member, *, cargo_texto: str) -> None:
        if ctx.guild is None:
            return
        if not self._checar_permissao(ctx):
            await self._sem_permissao(ctx)
            return

        role = _parse_role_text(ctx.guild, cargo_texto)
        if role is None:
            await ctx.send(f"{ctx.author.mention}, cargo nao encontrado.")
            return
        if role in membro.roles:
            await ctx.send(f"{membro.mention} ja possui o cargo {role.mention}.")
            return

        try:
            await membro.add_roles(role, reason=f"addrole por {ctx.author}")
        except discord.Forbidden:
            await ctx.send("Sem permissao para atribuir este cargo (verifique a hierarquia do bot).")
            return
        except discord.HTTPException as exc:
            await ctx.send(f"Nao foi possivel atribuir o cargo: {exc}")
            return

        await ctx.send(f"Cargo {role.mention} adicionado a {membro.mention}.")

    @commands.command(name="unrole")
    async def unrole_cmd(self, ctx: commands.Context, membro: discord.Member, *, cargo_texto: str) -> None:
        if ctx.guild is None:
            return
        if not self._checar_permissao(ctx):
            await self._sem_permissao(ctx)
            return

        role = _parse_role_text(ctx.guild, cargo_texto)
        if role is None:
            await ctx.send(f"{ctx.author.mention}, cargo nao encontrado.")
            return
        if role not in membro.roles:
            await ctx.send(f"{membro.mention} nao possui o cargo {role.mention}.")
            return

        try:
            await membro.remove_roles(role, reason=f"unrole por {ctx.author}")
        except discord.Forbidden:
            await ctx.send("Sem permissao para remover este cargo (verifique a hierarquia do bot).")
            return
        except discord.HTTPException as exc:
            await ctx.send(f"Nao foi possivel remover o cargo: {exc}")
            return

        await ctx.send(f"Cargo {role.mention} removido de {membro.mention}.")

    # ── !cargocall / !uncargocall ────────────────────────────────────────

    async def _selecionar_canal_voz(self, ctx: commands.Context) -> discord.VoiceChannel | None:
        embed = discord.Embed(
            title="Cargo por Call - Selecao de Canal",
            description="Selecione o canal de voz onde deseja aplicar cargos aos membros:",
            color=_COR_PAINEL,
        )
        if ctx.guild.icon:
            embed.set_thumbnail(url=ctx.guild.icon.url)
        embed.set_footer(text=f"Solicitado por {ctx.author.display_name}")
        embed.timestamp = discord.utils.utcnow()

        view = _VoiceChannelSelectView(ctx.author.id)
        msg = await ctx.send(embed=embed, view=view)
        await view.wait()
        try:
            await msg.delete()
        except discord.HTTPException:
            pass
        return view.canal_selecionado

    async def _cargo_em_call(
        self,
        ctx: commands.Context,
        canal: discord.VoiceChannel | None,
        cargo_texto: str | None,
        *,
        remover: bool,
    ) -> None:
        if ctx.guild is None:
            return
        if not self._checar_permissao(ctx):
            await self._sem_permissao(ctx)
            return

        if canal is None:
            canal = await self._selecionar_canal_voz(ctx)
            if canal is None:
                await ctx.send("Nenhum canal selecionado. Operacao cancelada.")
                return

        if not cargo_texto:
            await ctx.send(f"{ctx.author.mention}, mencione o cargo no comando. Ex: `!cargocall #call @Cargo`.")
            return

        role = _parse_role_text(ctx.guild, cargo_texto)
        if role is None:
            await ctx.send(f"{ctx.author.mention}, cargo nao encontrado.")
            return

        membros = [m for m in canal.members if not m.bot]
        if not membros:
            await ctx.send(f"Nao ha membros (nao-bot) conectados em {canal.mention} no momento.")
            return

        verbo_gerundio = "Removendo" if remover else "Adicionando"
        status = await ctx.send(
            f"{verbo_gerundio} o cargo {role.mention} para **{len(membros)}** membro(s) em {canal.mention}..."
        )

        sucesso = 0
        falhas = 0
        for membro in membros:
            try:
                if remover:
                    if role in membro.roles:
                        await membro.remove_roles(role, reason=f"uncargocall por {ctx.author}")
                        sucesso += 1
                else:
                    if role not in membro.roles:
                        await membro.add_roles(role, reason=f"cargocall por {ctx.author}")
                        sucesso += 1
            except discord.HTTPException:
                falhas += 1
            await asyncio.sleep(0.4)

        verbo = "removido de" if remover else "adicionado a"
        resultado = f"Cargo {role.mention} {verbo} **{sucesso}** membro(s) em {canal.mention}."
        if falhas:
            resultado += f" ({falhas} falha(s), verifique a hierarquia do cargo do bot.)"
        await status.edit(content=resultado)

    @commands.command(name="cargocall")
    async def cargocall_cmd(
        self,
        ctx: commands.Context,
        canal: discord.VoiceChannel | None = None,
        *,
        cargo_texto: str | None = None,
    ) -> None:
        await self._cargo_em_call(ctx, canal, cargo_texto, remover=False)

    @commands.command(name="uncargocall")
    async def uncargocall_cmd(
        self,
        ctx: commands.Context,
        canal: discord.VoiceChannel | None = None,
        *,
        cargo_texto: str | None = None,
    ) -> None:
        await self._cargo_em_call(ctx, canal, cargo_texto, remover=True)

    # ── !roleall / !unroleall ────────────────────────────────────────────

    async def _role_todos(self, ctx: commands.Context, cargo_texto: str, *, remover: bool) -> None:
        if ctx.guild is None:
            return
        if not self._checar_permissao(ctx):
            await self._sem_permissao(ctx)
            return

        role = _parse_role_text(ctx.guild, cargo_texto)
        if role is None:
            await ctx.send(f"{ctx.author.mention}, cargo nao encontrado.")
            return

        acao_txt = "remover o" if remover else "adicionar o"
        await ctx.send(
            f"Tem certeza que deseja {acao_txt} cargo {role.mention} "
            f"{'de' if remover else 'para'} **TODOS** os membros do servidor "
            f"(~{ctx.guild.member_count} membros)?\n"
            "Digite `sim` para confirmar ou qualquer outra coisa para cancelar. *(30 segundos)*"
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == ctx.author.id and m.channel.id == ctx.channel.id

        try:
            msg = await self.bot.wait_for("message", check=check, timeout=30)
        except asyncio.TimeoutError:
            await ctx.send("Tempo esgotado. Operacao cancelada.")
            return

        if msg.content.strip().lower() != "sim":
            await ctx.send("Operacao cancelada.")
            return

        if remover:
            membros = [m for m in ctx.guild.members if not m.bot and role in m.roles]
        else:
            membros = [m for m in ctx.guild.members if not m.bot and role not in m.roles]

        if not membros:
            await ctx.send("Nenhum membro precisa ser alterado.")
            return

        verbo_gerundio = "Removendo" if remover else "Adicionando"
        status = await ctx.send(f"{verbo_gerundio} o cargo {role.mention}... 0/{len(membros)}")

        sucesso = 0
        falhas = 0
        for i, membro in enumerate(membros):
            try:
                if remover:
                    await membro.remove_roles(role, reason=f"unroleall por {ctx.author}")
                else:
                    await membro.add_roles(role, reason=f"roleall por {ctx.author}")
                sucesso += 1
            except discord.HTTPException:
                falhas += 1
            await asyncio.sleep(0.4)
            if i % 20 == 0 or i == len(membros) - 1:
                try:
                    await status.edit(content=f"{verbo_gerundio} o cargo {role.mention}... {i + 1}/{len(membros)}")
                except discord.HTTPException:
                    pass

        verbo = "removido de" if remover else "adicionado a"
        resultado = f"Cargo {role.mention} {verbo} **{sucesso}** membro(s)."
        if falhas:
            resultado += f" ({falhas} falha(s), verifique a hierarquia do cargo do bot.)"
        await status.edit(content=resultado)

    @commands.command(name="roleall")
    async def roleall_cmd(self, ctx: commands.Context, *, cargo_texto: str) -> None:
        await self._role_todos(ctx, cargo_texto, remover=False)

    @commands.command(name="unroleall")
    async def unroleall_cmd(self, ctx: commands.Context, *, cargo_texto: str) -> None:
        await self._role_todos(ctx, cargo_texto, remover=True)

    # ── Comando de painel (fallback) ─────────────────────────────────────

    @commands.hybrid_command(name="cargocanalpanel", description="Abre o painel do sistema de Cargo/Canal.")
    async def cmd_panel(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        embed, view = await build_panel(ctx.guild, self.bot, ctx.bot.get_guild_config(ctx.guild.id), owner_id=ctx.author.id)
        await ctx.send(embed=embed, view=view, ephemeral=True)


async def setup(bot: Any) -> None:
    await bot.add_cog(CargoCanalCog(bot))
