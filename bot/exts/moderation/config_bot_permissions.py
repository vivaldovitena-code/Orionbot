from __future__ import annotations

from typing import Any

import discord
from discord.ext import commands

from bot.utils.bot_permissions import (
    PERMISSION_ACTIONS,
    get_action_config,
    save_action_config,
)


MENU_INFO = {
    "name": "Permissoes do Bot",
    "description": "Define cargos e usuarios autorizados a usar funcoes do bot.",
}

_COLOR = 0x8A2BE2
_ERROR_COLOR = 0xED4245
_SUCCESS_COLOR = 0x57F287


def _action_label(action_key: str) -> str:
    action = PERMISSION_ACTIONS.get(action_key)
    return action.label if action else action_key


def _format_roles(guild: discord.Guild, role_ids: list[int]) -> str:
    if not role_ids:
        return "`0` cargo(s)"
    values: list[str] = []
    for role_id in role_ids[:20]:
        role = guild.get_role(role_id)
        values.append(role.mention if role else f"`Cargo removido: {role_id}`")
    if len(role_ids) > 20:
        values.append(f"... +{len(role_ids) - 20}")
    return "
".join(values)


def _format_users(guild: discord.Guild, user_ids: list[int]) -> str:
    if not user_ids:
        return "`0` usuario(s)"
    values: list[str] = []
    for user_id in user_ids[:20]:
        member = guild.get_member(user_id)
        values.append(member.mention if member else f"<@{user_id}>")
    if len(user_ids) > 20:
        values.append(f"... +{len(user_ids) - 20}")
    return "
".join(values)


def _build_embed(bot: Any, guild: discord.Guild, selected_key: str | None) -> discord.Embed:
    label = _action_label(selected_key) if selected_key else "Nenhuma permissao selecionada"
    embed = discord.Embed(
        title=f"Gerenciando Permissoes - {guild.name}",
        description=(
            "Escolha se deseja adicionar um **cargo** ou **usuario** a esta permissao.
"
            f"Configurando: `{label}`"
        ),
        color=_COLOR,
    )

    if selected_key:
        cfg = get_action_config(bot, guild.id, selected_key)
        role_count = len(cfg["role_ids"])
        user_count = len(cfg["user_ids"])
        embed.add_field(name="Cargos Configurados", value=f"`{role_count}` cargo(s)", inline=False)
        embed.add_field(name="Usuarios Configurados", value=f"`{user_count}` usuario(s)", inline=False)
    else:
        embed.add_field(name="Cargos Configurados", value="`0` cargo(s)", inline=False)
        embed.add_field(name="Usuarios Configurados", value="`0` usuario(s)", inline=False)

    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
        embed.set_thumbnail(url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)
    return embed


def _info_embed(title: str, description: str, *, color: int = _COLOR) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=color)


# ========================================================================
# build_panel — PONTO DE ENTRADA EXIGIDO PELO MENU GERAL
# ========================================================================

async def build_panel(guild: discord.Guild, bot: Any, config: Any) -> tuple[discord.Embed, discord.ui.View]:
    """Ponto de entrada exigido pelo sistema de menu geral (bot.exts.backend.menu)."""
    owner_id = getattr(config, "owner_id", None)
    if owner_id is None and isinstance(config, dict):
        owner_id = config.get("owner_id")

    view = PermissionPanelView(bot, guild, owner_id)
    embed = _build_embed(bot, guild, view.selected_key)
    return embed, view


class PermissionSelect(discord.ui.Select):
    def __init__(self, view: "PermissionPanelView") -> None:
        options = [
            discord.SelectOption(
                label=action.label,
                value=action.key,
                description=action.description[:100],
                default=action.key == view.selected_key,
            )
            for action in PERMISSION_ACTIONS.values()
        ]
        super().__init__(
            placeholder="Selecione a permissao que deseja configurar",
            options=options,
            row=0,
        )
        self.panel_view = view

    async def callback(self, interaction: discord.Interaction) -> None:
        self.panel_view.selected_key = self.values[0]
        self.panel_view.rebuild()
        await interaction.response.edit_message(
            embed=_build_embed(self.panel_view.bot, self.panel_view.guild, self.panel_view.selected_key),
            view=self.panel_view,
        )


class PermissionPanelView(discord.ui.View):
    def __init__(self, bot: Any, guild: discord.Guild, owner_id: int, selected_key: str | None = None) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.guild = guild
        self.owner_id = owner_id
        self.selected_key = selected_key
        self.panel_message: discord.Message | None = None
        self.rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message("Voce nao pode interagir com este painel.", ephemeral=True)
        return False

    def rebuild(self) -> None:
        self.clear_items()
        self.add_item(PermissionSelect(self))
        disabled = self.selected_key is None
        self.add_item(_BackButton(disabled=disabled))
        self.add_item(_ListButton(disabled=disabled))
        self.add_item(_ListAllButton())
        self.add_item(_AddRoleButton(disabled=disabled))
        self.add_item(_AddUserButton(disabled=disabled))
        self.add_item(_RemoveRoleButton(disabled=disabled))
        self.add_item(_RemoveUserButton(disabled=disabled))

    async def refresh_panel(self) -> None:
        if self.panel_message is None:
            return
        try:
            await self.panel_message.edit(
                embed=_build_embed(self.bot, self.guild, self.selected_key),
                view=self,
            )
        except discord.HTTPException:
            pass


class _BackButton(discord.ui.Button):
    def __init__(self, *, disabled: bool) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=1, disabled=disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PermissionPanelView = self.view  # type: ignore[assignment]
        view.selected_key = None
        view.rebuild()
        await interaction.response.edit_message(embed=_build_embed(view.bot, view.guild, None), view=view)


class _ListButton(discord.ui.Button):
    def __init__(self, *, disabled: bool) -> None:
        super().__init__(label="Listar", style=discord.ButtonStyle.secondary, row=1, disabled=disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PermissionPanelView = self.view  # type: ignore[assignment]
        if view.selected_key is None:
            await interaction.response.send_message("Selecione uma permissao primeiro.", ephemeral=True)
            return
        cfg = get_action_config(view.bot, view.guild.id, view.selected_key)
        embed = _info_embed(f"Permissao: {_action_label(view.selected_key)}", "Configuracoes atuais")
        embed.add_field(name="Cargos", value=_format_roles(view.guild, cfg["role_ids"]), inline=False)
        embed.add_field(name="Usuarios", value=_format_users(view.guild, cfg["user_ids"]), inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


class _ListAllButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Listar Tudo", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PermissionPanelView = self.view  # type: ignore[assignment]
        lines: list[str] = []
        for action in PERMISSION_ACTIONS.values():
            cfg = get_action_config(view.bot, view.guild.id, action.key)
            lines.append(
                f"**{action.label}** - `{len(cfg['role_ids'])}` cargo(s), "
                f"`{len(cfg['user_ids'])}` usuario(s)"
            )
        await interaction.response.send_message(
            embed=_info_embed("Todas as Permissoes", "
".join(lines)),
            ephemeral=True,
        )


class _AddRoleButton(discord.ui.Button):
    def __init__(self, *, disabled: bool) -> None:
        super().__init__(label="Adicionar Cargo", style=discord.ButtonStyle.secondary, row=1, disabled=disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PermissionPanelView = self.view  # type: ignore[assignment]
        await interaction.response.send_message(
            embed=_info_embed("Adicionar Cargo", "Selecione um ou mais cargos para adicionar."),
            view=_RoleGrantView(view, remove=False),
            ephemeral=True,
        )


class _AddUserButton(discord.ui.Button):
    def __init__(self, *, disabled: bool) -> None:
        super().__init__(label="Adicionar Usuario", style=discord.ButtonStyle.secondary, row=1, disabled=disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PermissionPanelView = self.view  # type: ignore[assignment]
        await interaction.response.send_message(
            embed=_info_embed("Adicionar Usuario", "Selecione um ou mais usuarios para adicionar."),
            view=_UserGrantView(view, remove=False),
            ephemeral=True,
        )


class _RemoveRoleButton(discord.ui.Button):
    def __init__(self, *, disabled: bool) -> None:
        super().__init__(label="Remover Cargo", style=discord.ButtonStyle.danger, row=2, disabled=disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PermissionPanelView = self.view  # type: ignore[assignment]
        if view.selected_key is None:
            await interaction.response.send_message("Selecione uma permissao primeiro.", ephemeral=True)
            return
        cfg = get_action_config(view.bot, view.guild.id, view.selected_key)
        if not cfg["role_ids"]:
            await interaction.response.send_message("Nao ha cargos configurados nesta permissao.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=_info_embed("Remover Cargo", "Selecione os cargos que deseja remover."),
            view=_ConfiguredRoleRemoveView(view),
            ephemeral=True,
        )


class _RemoveUserButton(discord.ui.Button):
    def __init__(self, *, disabled: bool) -> None:
        super().__init__(label="Remover Usuario", style=discord.ButtonStyle.danger, row=2, disabled=disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PermissionPanelView = self.view  # type: ignore[assignment]
        if view.selected_key is None:
            await interaction.response.send_message("Selecione uma permissao primeiro.", ephemeral=True)
            return
        cfg = get_action_config(view.bot, view.guild.id, view.selected_key)
        if not cfg["user_ids"]:
            await interaction.response.send_message("Nao ha usuarios configurados nesta permissao.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=_info_embed("Remover Usuario", "Selecione os usuarios que deseja remover."),
            view=_ConfiguredUserRemoveView(view),
            ephemeral=True,
        )


class _RoleGrantSelect(discord.ui.RoleSelect):
    def __init__(self, parent_view: PermissionPanelView, *, remove: bool) -> None:
        super().__init__(
            placeholder="Selecione cargos...",
            min_values=1,
            max_values=10,
            row=0,
        )
        self.parent_view = parent_view
        self.remove = remove

    async def callback(self, interaction: discord.Interaction) -> None:
        key = self.parent_view.selected_key
        if key is None:
            await interaction.response.send_message("Selecione uma permissao primeiro.", ephemeral=True)
            return
        cfg = get_action_config(self.parent_view.bot, self.parent_view.guild.id, key)
        selected = {role.id for role in self.values}
        current = set(cfg["role_ids"])
        new_ids = current.difference(selected) if self.remove else current.union(selected)
        save_action_config(self.parent_view.bot, self.parent_view.guild.id, key, role_ids=new_ids)
        await self.parent_view.refresh_panel()
        action = "removido(s)" if self.remove else "adicionado(s)"
        await interaction.response.edit_message(
            embed=_info_embed("Permissao atualizada", f"Cargo(s) {action} com sucesso.", color=_SUCCESS_COLOR),
            view=None,
        )


class _RoleGrantView(discord.ui.View):
    def __init__(self, parent_view: PermissionPanelView, *, remove: bool) -> None:
        super().__init__(timeout=120)
        self.add_item(_RoleGrantSelect(parent_view, remove=remove))


class _UserGrantSelect(discord.ui.UserSelect):
    def __init__(self, parent_view: PermissionPanelView, *, remove: bool) -> None:
        super().__init__(
            placeholder="Selecione usuarios...",
            min_values=1,
            max_values=10,
            row=0,
        )
        self.parent_view = parent_view
        self.remove = remove

    async def callback(self, interaction: discord.Interaction) -> None:
        key = self.parent_view.selected_key
        if key is None:
            await interaction.response.send_message("Selecione uma permissao primeiro.", ephemeral=True)
            return
        cfg = get_action_config(self.parent_view.bot, self.parent_view.guild.id, key)
        selected = {user.id for user in self.values}
        current = set(cfg["user_ids"])
        new_ids = current.difference(selected) if self.remove else current.union(selected)
        save_action_config(self.parent_view.bot, self.parent_view.guild.id, key, user_ids=new_ids)
        await self.parent_view.refresh_panel()
        action = "removido(s)" if self.remove else "adicionado(s)"
        await interaction.response.edit_message(
            embed=_info_embed("Permissao atualizada", f"Usuario(s) {action} com sucesso.", color=_SUCCESS_COLOR),
            view=None,
        )


class _UserGrantView(discord.ui.View):
    def __init__(self, parent_view: PermissionPanelView, *, remove: bool) -> None:
        super().__init__(timeout=120)
        self.add_item(_UserGrantSelect(parent_view, remove=remove))


class _ConfiguredRoleRemoveSelect(discord.ui.Select):
    def __init__(self, parent_view: PermissionPanelView) -> None:
        key = parent_view.selected_key or ""
        cfg = get_action_config(parent_view.bot, parent_view.guild.id, key)
        options: list[discord.SelectOption] = []
        for role_id in cfg["role_ids"][:25]:
            role = parent_view.guild.get_role(role_id)
            label = role.name if role else f"Cargo removido {role_id}"
            options.append(discord.SelectOption(label=label[:100], value=str(role_id)))
        super().__init__(placeholder="Remover cargos...", min_values=1, max_values=len(options), options=options)
        self.parent_view = parent_view

    async def callback(self, interaction: discord.Interaction) -> None:
        key = self.parent_view.selected_key
        if key is None:
            await interaction.response.send_message("Selecione uma permissao primeiro.", ephemeral=True)
            return
        cfg = get_action_config(self.parent_view.bot, self.parent_view.guild.id, key)
        selected = {int(value) for value in self.values}
        save_action_config(
            self.parent_view.bot,
            self.parent_view.guild.id,
            key,
            role_ids=set(cfg["role_ids"]).difference(selected),
        )
        await self.parent_view.refresh_panel()
        await interaction.response.edit_message(
            embed=_info_embed("Permissao atualizada", "Cargo(s) removido(s) com sucesso.", color=_SUCCESS_COLOR),
            view=None,
        )


class _ConfiguredRoleRemoveView(discord.ui.View):
    def __init__(self, parent_view: PermissionPanelView) -> None:
        super().__init__(timeout=120)
        self.add_item(_ConfiguredRoleRemoveSelect(parent_view))


class _ConfiguredUserRemoveSelect(discord.ui.Select):
    def __init__(self, parent_view: PermissionPanelView) -> None:
        key = parent_view.selected_key or ""
        cfg = get_action_config(parent_view.bot, parent_view.guild.id, key)
        options: list[discord.SelectOption] = []
        for user_id in cfg["user_ids"][:25]:
            member = parent_view.guild.get_member(user_id)
            label = member.display_name if member else f"Usuario {user_id}"
            options.append(discord.SelectOption(label=label[:100], value=str(user_id)))
        super().__init__(placeholder="Remover usuarios...", min_values=1, max_values=len(options), options=options)
        self.parent_view = parent_view

    async def callback(self, interaction: discord.Interaction) -> None:
        key = self.parent_view.selected_key
        if key is None:
            await interaction.response.send_message("Selecione uma permissao primeiro.", ephemeral=True)
            return
        cfg = get_action_config(self.parent_view.bot, self.parent_view.guild.id, key)
        selected = {int(value) for value in self.values}
        save_action_config(
            self.parent_view.bot,
            self.parent_view.guild.id,
            key,
            user_ids=set(cfg["user_ids"]).difference(selected),
        )
        await self.parent_view.refresh_panel()
        await interaction.response.edit_message(
            embed=_info_embed("Permissao atualizada", "Usuario(s) removido(s) com sucesso.", color=_SUCCESS_COLOR),
            view=None,
        )


class _ConfiguredUserRemoveView(discord.ui.View):
    def __init__(self, parent_view: PermissionPanelView) -> None:
        super().__init__(timeout=120)
        self.add_item(_ConfiguredUserRemoveSelect(parent_view))


class BotPermissionsCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.hybrid_command(
        name="permissoesbot",
        aliases=("permsbot", "permissaobot"),
        description="Abre o painel de gerenciamento de permissoes do bot.",
    )
    async def permissions_panel(self, ctx: commands.Context) -> None:
        if ctx.guild is None:
            await ctx.send("Este comando so pode ser usado num servidor.", ephemeral=True)
            return
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Sem permissao.", ephemeral=True)
            return

        view = PermissionPanelView(self.bot, ctx.guild, ctx.author.id)
        message = await ctx.send(
            embed=_build_embed(self.bot, ctx.guild, view.selected_key),
            view=view,
            ephemeral=True,
        )
        view.panel_message = message


async def setup(bot: Any) -> None:
    await bot.add_cog(BotPermissionsCog(bot))