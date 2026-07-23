from __future__ import annotations

import copy
import re
from datetime import datetime, timezone

import discord
from discord.ext import commands
from discord.http import Route

from bot.utils.panels import SectionConfigView

# ===========================================================================
# Metadados do modulo
# ===========================================================================

MENU_INFO = {"name": "Dama de Ouro", "description": "Define o(s) cargo(s) de Dama de Ouro"}

SECTION = "dama_de_ouro"
TITLE = "Painel de Configuracoes"
DESCRIPTION = "Aqui voce pode configurar o cargo de Dama de Ouro.\nReaja abaixo para configurar."

# Secao do modulo de permissoes (arquivo permissao_dama_de_ouro.py) — lida
# diretamente daqui para validar quem pode usar !pdo e qual o limite dele.
PERM_SECTION = "permissao_dama_de_ouro"

DEFAULTS: dict = {
    "cargos_dama": [],   # list[int] - cargo(s) atribuidos a quem vira "dama"
    "damas": {},         # target_id (str) -> {"added_by": author_id, "timestamp": int}
    "usos": {},          # author_id (str) -> quantidade de vezes que ja usou !pdo
}

_COR_PAINEL = 0x8B5CF6
_MENTION_RE = re.compile(r"<@!?(\d+)>")


# ===========================================================================
# Helpers gerais
# ===========================================================================

def _cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    section = full.setdefault(SECTION, {})
    merged = copy.deepcopy(DEFAULTS)
    merged.update(section)
    full[SECTION] = merged
    return merged


def _perm_cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    section = full.get(PERM_SECTION, {})
    return {"cargos_permissao": section.get("cargos_permissao", {})}


async def _save(bot, guild_id: int) -> None:
    full_config = bot.get_guild_config(guild_id)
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


def _info_embed(text: str, *, title: str | None = None, color: int = _COR_PAINEL) -> discord.Embed:
    embed = discord.Embed(description=text, color=color)
    if title:
        embed.title = title
    return embed


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    return interaction.user.id == owner_id


def _find_guild_id(bot, owner_id: int) -> int | None:
    """Encontra o servidor do painel a partir do dono (owner_id), sem depender
    de nenhum atributo customizado no bot."""
    for guild in bot.guilds:
        if guild.get_member(owner_id) is not None:
            return guild.id
    return None


def _fmt_cargos_dama(guild: discord.Guild, cargos: list[int]) -> str:
    if not cargos:
        return "Nenhum cargo configurado."
    mentions = []
    for role_id in cargos:
        role = guild.get_role(role_id)
        mentions.append(role.mention if role else f"Cargo removido ({role_id})")
    return " ".join(mentions)


def _limite_do_membro(bot, guild_id: int, member: discord.Member) -> int:
    """Maior limite entre os cargos com permissao que o membro possui (0 se nenhum)."""
    perm_cfg = _perm_cfg(bot, guild_id)
    cargos_permissao: dict = perm_cfg.get("cargos_permissao", {})
    member_role_ids = {r.id for r in member.roles}
    limites = [
        int(limite)
        for role_id, limite in cargos_permissao.items()
        if int(role_id) in member_role_ids
    ]
    return max(limites) if limites else 0


# ===========================================================================
# build_panel — embed principal (igual ao print anexado)
# ===========================================================================

async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = _cfg(bot, guild.id)
    cargos_dama = cfg.get("cargos_dama", [])

    embed = discord.Embed(color=_COR_PAINEL)
    embed.set_author(
        name=f"Painel de Configuracoes - {guild.name}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.description = DESCRIPTION
    embed.add_field(name="Cargo de Dama de Ouro", value=_fmt_cargos_dama(guild, cargos_dama), inline=False)

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    embed.set_footer(
        text=f"{guild.name} \u00a9 \u2022 Hoje as {datetime.now().strftime('%H:%M')}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ===========================================================================
# ConfigView principal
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
        self._setup_items()

    def _setup_items(self) -> None:
        to_keep = []
        for item in self.children:
            cls_name = type(item).__name__
            if cls_name in ("BackToModuleButton", "HomeButton"):
                to_keep.append(item)

        self.clear_items()

        guild_id = _find_guild_id(self.bot, self.owner_id)
        cfg = dict(DEFAULTS)
        if guild_id:
            cfg = _cfg(self.bot, guild_id)

        for item in to_keep:
            if type(item).__name__ == "BackToModuleButton":
                self.add_item(item)

        self.add_item(_BtnAdicionarCargo(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnRemoverCargo(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnLimparDamas(self.bot, self.owner_id, self.module_slug))

        for item in to_keep:
            if type(item).__name__ == "HomeButton":
                self.add_item(item)


async def _refresh_panel_message(interaction: discord.Interaction, bot, owner_id: int, module_slug: str) -> None:
    try:
        guild = interaction.guild
        full_config = bot.get_guild_config(guild.id)
        embed = await build_panel(guild, bot, full_config)
        view = ConfigView(bot, owner_id, module_slug)
        original = interaction.message
        if original is not None and original.author.id == bot.user.id:
            await original.edit(embed=embed, view=view)
    except Exception:
        pass


# ===========================================================================
# Botao: Adicionar Cargo
# ===========================================================================

class _AdicionarCargoSelect(discord.ui.RoleSelect):
    def __init__(self):
        super().__init__(placeholder="Selecione o(s) cargo(s) de Dama de Ouro...", min_values=1, max_values=25, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _AdicionarCargoView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        atuais = set(cfg.get("cargos_dama", []))
        for role in self.values:
            atuais.add(role.id)
        cfg["cargos_dama"] = list(atuais)
        await _save(view.bot, guild.id)

        await interaction.response.edit_message(
            embed=_info_embed("Cargo(s) de Dama de Ouro adicionados com sucesso!", title="Adicionar Cargo"),
            view=None,
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _AdicionarCargoView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_AdicionarCargoSelect())


class _BtnAdicionarCargo(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Adicionar Cargo", style=discord.ButtonStyle.primary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = _AdicionarCargoView(self._bot, self._owner_id, self._module_slug)
        await interaction.response.send_message(
            embed=_info_embed("Selecione o(s) cargo(s) que serao considerados Dama de Ouro:", title="Adicionar Cargo"),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Botao: Remover Cargo
# ===========================================================================

class _RemoverCargoSelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild, cargos: list[int]):
        options = []
        for role_id in cargos:
            role = guild.get_role(role_id)
            label = role.name if role else f"Cargo removido ({role_id})"
            options.append(discord.SelectOption(label=label[:100], value=str(role_id)))
        super().__init__(placeholder="Remover cargo de Dama de Ouro...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _RemoverCargoView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        cfg["cargos_dama"] = [c for c in cfg.get("cargos_dama", []) if str(c) != self.values[0]]
        await _save(view.bot, guild.id)

        await interaction.response.edit_message(
            embed=_info_embed("Cargo removido da lista de Dama de Ouro.", title="Remover Cargo"), view=None
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _RemoverCargoView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, guild: discord.Guild, cargos: list[int]):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_RemoverCargoSelect(guild, cargos))


class _BtnRemoverCargo(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict):
        super().__init__(
            label="Remover Cargo",
            style=discord.ButtonStyle.danger,
            row=0,
            disabled=not cfg.get("cargos_dama"),
        )
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        cargos = cfg.get("cargos_dama", [])
        if not cargos:
            await interaction.response.send_message(embed=_info_embed("Nenhum cargo configurado."), ephemeral=True)
            return
        view = _RemoverCargoView(self._bot, self._owner_id, self._module_slug, guild, cargos)
        await interaction.response.send_message(
            embed=_info_embed("Selecione o cargo que deseja remover:", title="Remover Cargo"),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Botao: Limpar Damas
# ===========================================================================

class _LimparConfirmButton(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Confirmar", style=discord.ButtonStyle.danger, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        await interaction.response.defer()
        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        cargos_dama = cfg.get("cargos_dama", [])

        removidos = 0
        for target_id in list(cfg.get("damas", {}).keys()):
            member = guild.get_member(int(target_id))
            if member:
                for role_id in cargos_dama:
                    role = guild.get_role(role_id)
                    if role and role in member.roles:
                        try:
                            await member.remove_roles(role, reason="Limpar Damas")
                        except discord.HTTPException:
                            pass
                removidos += 1

        cfg["damas"] = {}
        cfg["usos"] = {}
        await _save(self._bot, guild.id)

        await interaction.followup.send(
            embed=_info_embed(f"Todas as damas foram removidas! ({removidos} usuario(s) afetado(s))"), ephemeral=True
        )
        await _refresh_panel_message(interaction, self._bot, self._owner_id, self._module_slug)


class _LimparCancelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(embed=_info_embed("Cancelado."), view=None)


class _BtnLimparDamas(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Limpar Damas", style=discord.ButtonStyle.danger, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = discord.ui.View(timeout=60)
        view.add_item(_LimparConfirmButton(self._bot, self._owner_id, self._module_slug))
        view.add_item(_LimparCancelButton())
        await interaction.response.send_message(
            embed=_info_embed(
                "Tem certeza que deseja remover TODAS as damas atuais? Isso remove o cargo de "
                "Dama de Ouro de todos os usuarios e zera os limites de uso.",
                title="Limpar Damas",
                color=0xE74C3C,
            ),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Components V2 — container "Damas de {author}"
# (baseado no exemplo ContainerBuilder fornecido, traduzido para payload cru)
# ===========================================================================

async def _http_post(bot, channel_id: int, payload: dict) -> dict:
    route = Route("POST", "/channels/{channel_id}/messages", channel_id=channel_id)
    return await bot.http.request(route, json=payload)


async def _http_patch(bot, channel_id: int, message_id: int, payload: dict) -> dict:
    route = Route(
        "PATCH", "/channels/{channel_id}/messages/{message_id}", channel_id=channel_id, message_id=message_id
    )
    return await bot.http.request(route, json=payload)


def _build_damas_container(guild: discord.Guild, author: discord.abc.User, cfg: dict) -> dict:
    damas = cfg.get("damas", {})
    entradas = [
        (target_id, dados)
        for target_id, dados in damas.items()
        if dados.get("added_by") == author.id
    ]
    entradas.sort(key=lambda item: item[1].get("timestamp", 0), reverse=True)

    if entradas:
        linhas = [f"<@{tid}> | <t:{dados.get('timestamp', 0)}:R>" for tid, dados in entradas]
        lista_txt = "\n".join(linhas)
        thumb_url = None
        first_id = entradas[0][0]
        member = guild.get_member(int(first_id))
        if member:
            thumb_url = member.display_avatar.url
    else:
        lista_txt = "Nenhuma dama de ouro adicionada ainda."
        thumb_url = author.display_avatar.url if hasattr(author, "display_avatar") else None

    section: dict = {
        "type": 9,
        "components": [
            {"type": 10, "content": "\U0001f48d Damas:"},
            {"type": 10, "content": lista_txt},
        ],
    }
    if thumb_url:
        section["accessory"] = {"type": 11, "media": {"url": thumb_url}}

    container = {
        "type": 17,
        "accent_color": _COR_PAINEL,
        "components": [
            {"type": 10, "content": f"**Damas de Ouro de {author.display_name}**"},
            section,
            {"type": 14, "divider": True, "spacing": 1},
            {
                "type": 1,
                "components": [
                    {
                        "type": 2,
                        "style": 2,
                        "label": "Adicionar Dama",
                        "custom_id": f"pdo_add:{author.id}",
                    },
                    {
                        "type": 2,
                        "style": 4,
                        "label": "Remover Dama",
                        "custom_id": f"pdo_remove:{author.id}",
                    },
                ],
            },
        ],
    }

    return {
        "components": [container],
        "flags": 1 << 15,  # IS_COMPONENTS_V2
        "embeds": [],
        "attachments": [],
        "content": "",
    }


# ===========================================================================
# Cog — comandos !pdo / !listapdo + logica dos botoes Adicionar/Remover Dama
# ===========================================================================

class DamaDeOuroCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # -----------------------------------------------------------------
    # !pdo @membro
    # -----------------------------------------------------------------
    @commands.command(name="pdo")
    @commands.guild_only()
    async def pdo(self, ctx: commands.Context, membro: discord.Member | None = None) -> None:
        guild = ctx.guild
        cfg = _cfg(self.bot, guild.id)
        cargos_dama = cfg.get("cargos_dama", [])

        if not cargos_dama:
            await ctx.reply(embed=_info_embed("Nenhum cargo de Dama de Ouro configurado ainda."))
            return

        if membro is None:
            await ctx.reply(embed=_info_embed("Mencione um membro. Ex: `!pdo @membro`"))
            return

        limite = _limite_do_membro(self.bot, guild.id, ctx.author)
        if limite <= 0:
            await ctx.reply(embed=_info_embed("Voce nao tem permissao para usar este comando."))
            return

        usos = cfg.setdefault("usos", {})
        usados = usos.get(str(ctx.author.id), 0)
        if usados >= limite:
            await ctx.reply(
                embed=_info_embed(f"Voce ja atingiu o seu limite de **{limite}** uso(s) deste comando.")
            )
            return

        for role_id in cargos_dama:
            role = guild.get_role(role_id)
            if role:
                try:
                    await membro.add_roles(role, reason=f"Dama de Ouro - adicionado por {ctx.author}")
                except discord.HTTPException:
                    pass

        cfg.setdefault("damas", {})[str(membro.id)] = {
            "added_by": ctx.author.id,
            "timestamp": int(datetime.now(timezone.utc).timestamp()),
        }
        usos[str(ctx.author.id)] = usados + 1
        await _save(self.bot, guild.id)

        payload = _build_damas_container(guild, ctx.author, cfg)
        await _http_post(self.bot, ctx.channel.id, payload)

    # -----------------------------------------------------------------
    # !listapdo
    # -----------------------------------------------------------------
    @commands.command(name="listapdo")
    @commands.guild_only()
    async def listapdo(self, ctx: commands.Context) -> None:
        guild = ctx.guild
        cfg = _cfg(self.bot, guild.id)
        payload = _build_damas_container(guild, ctx.author, cfg)
        await _http_post(self.bot, ctx.channel.id, payload)

    # -----------------------------------------------------------------
    # Botoes "Adicionar Dama" / "Remover Dama" no container V2
    # -----------------------------------------------------------------
    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = interaction.data.get("custom_id", "") if interaction.data else ""
        if not custom_id.startswith("pdo_add:") and not custom_id.startswith("pdo_remove:"):
            return

        acao, _, author_id_raw = custom_id.partition(":")
        try:
            author_id = int(author_id_raw)
        except ValueError:
            return

        if interaction.user.id != author_id and not (
            isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.administrator
        ):
            await interaction.response.send_message(
                embed=_info_embed("Apenas quem gerou esta lista pode usar estes botoes."), ephemeral=True
            )
            return

        guild = interaction.guild
        if acao == "pdo_add":
            await self._fluxo_adicionar(interaction, guild, author_id)
        else:
            await self._fluxo_remover(interaction, guild, author_id)

    async def _fluxo_adicionar(self, interaction: discord.Interaction, guild: discord.Guild, author_id: int) -> None:
        cfg = _cfg(self.bot, guild.id)
        cargos_dama = cfg.get("cargos_dama", [])
        if not cargos_dama:
            await interaction.response.send_message(
                embed=_info_embed("Nenhum cargo de Dama de Ouro configurado ainda."), ephemeral=True
            )
            return

        author = interaction.user
        limite = _limite_do_membro(self.bot, guild.id, author) if isinstance(author, discord.Member) else 0
        usados = cfg.get("usos", {}).get(str(author_id), 0)
        if limite <= 0:
            await interaction.response.send_message(
                embed=_info_embed("Voce nao tem permissao para usar este sistema."), ephemeral=True
            )
            return
        if usados >= limite:
            await interaction.response.send_message(
                embed=_info_embed(f"Voce ja atingiu o seu limite de **{limite}** uso(s)."), ephemeral=True
            )
            return

        await interaction.response.send_message(
            embed=_info_embed(f"{author.mention}, mencione um membro para adicionar como Dama de Ouro"),
            ephemeral=True,
        )

        channel = interaction.channel

        def check(m: discord.Message) -> bool:
            return m.author.id == author_id and m.channel.id == channel.id

        try:
            msg = await self.bot.wait_for("message", check=check, timeout=60)
        except TimeoutError:
            await interaction.followup.send(embed=_info_embed("Tempo esgotado."), ephemeral=True)
            return

        match = _MENTION_RE.search(msg.content)
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        if not match:
            await interaction.followup.send(embed=_info_embed("Nenhuma mencao valida encontrada."), ephemeral=True)
            return

        membro = guild.get_member(int(match.group(1)))
        if membro is None:
            await interaction.followup.send(embed=_info_embed("Membro nao encontrado no servidor."), ephemeral=True)
            return

        cfg = _cfg(self.bot, guild.id)
        for role_id in cargos_dama:
            role = guild.get_role(role_id)
            if role:
                try:
                    await membro.add_roles(role, reason=f"Dama de Ouro - adicionado por {author}")
                except discord.HTTPException:
                    pass

        cfg.setdefault("damas", {})[str(membro.id)] = {
            "added_by": author_id,
            "timestamp": int(datetime.now(timezone.utc).timestamp()),
        }
        usos = cfg.setdefault("usos", {})
        usos[str(author_id)] = usos.get(str(author_id), 0) + 1
        await _save(self.bot, guild.id)

        payload = _build_damas_container(guild, author, cfg)
        try:
            await _http_patch(self.bot, interaction.channel_id, interaction.message.id, payload)
        except discord.HTTPException:
            pass
        await interaction.followup.send(embed=_info_embed(f"{membro.mention} adicionado(a) como Dama de Ouro!"), ephemeral=True)

    async def _fluxo_remover(self, interaction: discord.Interaction, guild: discord.Guild, author_id: int) -> None:
        author = interaction.user
        await interaction.response.send_message(
            embed=_info_embed(f"{author.mention}, mencione o membro que deseja remover como Dama de Ouro"),
            ephemeral=True,
        )

        channel = interaction.channel

        def check(m: discord.Message) -> bool:
            return m.author.id == author_id and m.channel.id == channel.id

        try:
            msg = await self.bot.wait_for("message", check=check, timeout=60)
        except TimeoutError:
            await interaction.followup.send(embed=_info_embed("Tempo esgotado."), ephemeral=True)
            return

        match = _MENTION_RE.search(msg.content)
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        if not match:
            await interaction.followup.send(embed=_info_embed("Nenhuma mencao valida encontrada."), ephemeral=True)
            return

        target_id = match.group(1)
        cfg = _cfg(self.bot, guild.id)
        dados = cfg.get("damas", {}).get(target_id)
        if dados is None or dados.get("added_by") != author_id:
            await interaction.followup.send(
                embed=_info_embed("Este membro nao esta na sua lista de damas."), ephemeral=True
            )
            return

        membro = guild.get_member(int(target_id))
        if membro:
            for role_id in cfg.get("cargos_dama", []):
                role = guild.get_role(role_id)
                if role and role in membro.roles:
                    try:
                        await membro.remove_roles(role, reason=f"Dama de Ouro removida por {author}")
                    except discord.HTTPException:
                        pass

        cfg.get("damas", {}).pop(target_id, None)
        await _save(self.bot, guild.id)

        payload = _build_damas_container(guild, author, cfg)
        try:
            await _http_patch(self.bot, interaction.channel_id, interaction.message.id, payload)
        except discord.HTTPException:
            pass
        await interaction.followup.send(embed=_info_embed("Dama removida com sucesso."), ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(DamaDeOuroCog(bot))
