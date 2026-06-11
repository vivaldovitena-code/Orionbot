from __future__ import annotations
import asyncio
from datetime import datetime, timezone
from typing import Any

import discord
from discord.ext import commands
from discord.http import Route
from bot.utils.panels import SectionConfigView, build_section_panel

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------
MENU_INFO = {
    "name": "Formulario",
    "description": "Cria formularios e questionarios de inscricao para utilizadores.",
}
SECTION = "config_help_form"
TITLE = "Formulario"
DESCRIPTION = "Cria formularios e questionarios de inscricao para utilizadores."
DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "log_channel_id": None,
    "forms": {},
}
MAX_FORMS = 5
MAX_QUESTIONS = 10

_BUTTON_COLORS: dict[str, discord.ButtonStyle] = {
    "Azul":     discord.ButtonStyle.primary,
    "Cinzento": discord.ButtonStyle.secondary,
    "Verde":    discord.ButtonStyle.success,
    "Vermelho": discord.ButtonStyle.danger,
}
_BUTTON_COLORS_DEFAULT = "Azul"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = value
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _next_form_id(forms: dict) -> str | None:
    existing = set(forms.keys())
    for i in range(1, MAX_FORMS + 1):
        key = f"form_{i}"
        if key not in existing:
            return key
    return None


def _parse_channel(guild: discord.Guild, raw: str) -> discord.TextChannel | None:
    raw = raw.strip()
    if raw.startswith("<#") and raw.endswith(">"):
        raw = raw[2:-1]
    if raw.isdigit():
        ch = guild.get_channel(int(raw))
        if isinstance(ch, discord.TextChannel):
            return ch
        return None
    for ch in guild.text_channels:
        if ch.name == raw.lstrip("#"):
            return ch
    return None


def _fmt_channel(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "N/A"
    ch = guild.get_channel(channel_id)
    return ch.mention if ch else "N/A"


def _fmt_roles(guild: discord.Guild, role_ids: list[int]) -> str:
    if not role_ids:
        return "N/A"
    mentions = [guild.get_role(rid).mention for rid in role_ids if guild.get_role(rid)]
    return ", ".join(mentions) if mentions else "N/A"


# ---------------------------------------------------------------------------
# Embed builders — gerais
# ---------------------------------------------------------------------------
def _build_main_embed(guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.title = TITLE
    embed.description = DESCRIPTION
    embed.set_footer(
        text=f"{guild.name}  \u2022  {datetime.now(timezone.utc).strftime('%d/%m/%Y')}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


def _build_gerenciar_embed(guild: discord.Guild, forms: dict) -> discord.Embed:
    configured = len(forms)
    slots = MAX_FORMS - configured
    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.title = f"{guild.name}  \u2014  Gerenciar Formularios"
    embed.description = (
        "Selecione um formulario no menu abaixo para acessar suas configuracoes.\n"
        "Voce pode editar perguntas, canais, aprovacao, embeds e muito mais."
    )
    embed.add_field(name="Formularios configurados", value=str(configured), inline=True)
    embed.add_field(name="Slots disponiveis", value=f"{slots} restante(s)", inline=True)
    if forms:
        lines = []
        for fid, fdata in forms.items():
            ch = guild.get_channel(fdata.get("channel_id", 0))
            ch_mention = ch.mention if ch else "canal removido"
            lines.append(f"**{fdata['name']}**  \u2014  {ch_mention}")
        embed.add_field(name="Formularios", value="\n".join(lines), inline=False)
    embed.set_footer(
        text=f"{guild.name}  \u2022  Selecione um formulario para continuar  \u2022  "
             f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


def _build_form_detail_embed(guild: discord.Guild, fid: str, fdata: dict) -> discord.Embed:
    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.title = f"{guild.name}  \u2014  Gerenciando Formulario"
    embed.description = f"**{fdata['name']}**"

    canal_painel = _fmt_channel(guild, fdata.get("panel_channel_id"))
    canal_ficha  = _fmt_channel(guild, fdata.get("sheet_channel_id"))
    canal_logs   = _fmt_channel(guild, fdata.get("log_channel_id"))
    cargos_resp  = _fmt_roles(guild, fdata.get("responsible_role_ids", []))

    embed.add_field(
        name="Informacoes",
        value=(
            f"Canal Painel: {canal_painel}\n"
            f"Canal Ficha: {canal_ficha}\n"
            f"Canal Logs (global): {canal_logs}\n"
            f"Cargos Responsaveis: {cargos_resp}"
        ),
        inline=False,
    )

    questions     = fdata.get("questions", [])
    botao         = fdata.get("button_label") or "nao configurado"
    categoria_str = _fmt_channel(guild, fdata.get("category_id"))
    aprovacao_str = _fmt_roles(guild, fdata.get("approval_roles", [])) or "Def: Cargos"
    limitar_envio = "sim" if fdata.get("limit_one_submission", False) else "nao"

    embed.add_field(
        name="Configuracoes",
        value=(
            f"Perguntas: {len(questions)}\n"
            f"Botao: {botao}\n"
            f"Categoria: {categoria_str}\n"
            f"Aprovacao: {aprovacao_str}\n"
            f"Limitar 1 envio: {limitar_envio}"
        ),
        inline=False,
    )

    embed.add_field(
        name="Observacoes",
        value=(
            "Canal Ficha: canal onde a ficha de revisao sera enviada apos o preenchimento.\n"
            "Cargos Responsaveis: cargos que poderao visualizar e revisar as fichas em tempo real.\n"
            "Aprovacao: define o modo de aprovacao — Def: Cargos concede acesso automaticamente ao aprovado. "
            "Abrir Ticket cria um canal privado para continuar o processo.\n"
            "Canal Logs: canal global onde o bot envia o resumo de aprovacoes e reprovacoes."
        ),
        inline=False,
    )

    embed.set_footer(
        text=f"{guild.name}  \u2022  Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


def _build_configurar_canais_embed(guild: discord.Guild, fdata: dict) -> discord.Embed:
    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.title = f"{guild.name}  \u2014  Configurar Canais"
    embed.description = (
        "Configure os canais utilizados por este formulario.\n"
        "Selecione nos menus abaixo e as alteracoes sao salvas automaticamente."
    )
    embed.add_field(
        name="Canal de Logs",
        value=(
            "Canal **global**, compartilhado por todos os formularios do servidor.\n"
            "Apos a decisao do staff (aprovar ou reprovar), o resumo chega aqui."
        ),
        inline=False,
    )
    embed.add_field(
        name="Canal de Ficha",
        value=(
            "Canal **exclusivo** deste formulario.\n"
            "Apos o utilizador preencher, a ficha com as respostas vai para este canal "
            "para o staff rever e tomar a decisao de aprovacao ou reprovacao."
        ),
        inline=False,
    )
    embed.set_footer(
        text=(
            f"Selecione os canais nos menus abaixo  \u2022  "
            f"As alteracoes sao salvas em tempo real  \u2022  "
            f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}"
        ),
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


def _build_cargos_responsaveis_embed(guild: discord.Guild, fdata: dict) -> discord.Embed:
    role_ids: list[int] = fdata.get("responsible_role_ids", [])
    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.title = f"{guild.name}  \u2014  Cargos Responsaveis"
    embed.description = (
        "Selecione os cargos que poderao revisar e aprovar as respostas dos formularios.\n"
        "Selecionar um cargo que ja esta na lista ira remove-lo."
    )
    embed.add_field(
        name="Como funciona",
        value=(
            "Esses cargos poderao acompanhar os formularios em tempo real, visualizar as "
            "respostas enquanto o usuario preenche e tambem agir nas etapas de aprovacao.\n"
            "Dependendo da modalidade escolhida, esses cargos podem aprovar ou recusar "
            "diretamente o envio, ou apenas acompanhar o fluxo.\n"
            "O sistema respeita essa hierarquia para que so quem foi autorizado tenha "
            "acesso ao conteudo em andamento."
        ),
        inline=False,
    )
    if role_ids:
        mentions = [
            guild.get_role(rid).mention
            for rid in role_ids
            if guild.get_role(rid)
        ]
        embed.add_field(
            name="Cargos configurados",
            value="\n".join(mentions) if mentions else "Nenhum",
            inline=False,
        )
    embed.set_footer(
        text=(
            f"Selecione os cargos no menu abaixo  \u2022  "
            f"As alteracoes sao salvas em tempo real  \u2022  "
            f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}"
        ),
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


def _build_configurar_botao_embed(guild: discord.Guild, fdata: dict) -> discord.Embed:
    label  = fdata.get("button_label") or "Abrir Formulario"
    emoji  = fdata.get("button_emoji") or "Nenhum"
    cor    = fdata.get("button_color") or _BUTTON_COLORS_DEFAULT

    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.title = f"{guild.name}  \u2014  Configurar Botao"
    embed.description = (
        "Personalize o botao que os membros vao clicar para abrir o formulario.\n"
        "As alteracoes sao refletidas no preview abaixo em tempo real."
    )
    embed.add_field(name="Label",  value=label,  inline=True)
    embed.add_field(name="Emoji",  value=emoji,  inline=True)
    embed.add_field(name="Cor",    value=cor,    inline=True)
    preview_emoji = f"{emoji} " if emoji != "Nenhum" else ""
    embed.add_field(
        name="Preview",
        value=f"`{preview_emoji}{label}`  ({cor})",
        inline=False,
    )
    embed.set_footer(
        text=(
            f"Use os botoes abaixo para editar  \u2022  "
            f"Clique em Salvar para confirmar  \u2022  "
            f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}"
        ),
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


def _build_categoria_embed(guild: discord.Guild, fdata: dict) -> discord.Embed:
    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.title = f"{guild.name}  \u2014  Categoria"
    embed.description = (
        "Selecione a categoria onde o bot vai criar o canal temporario "
        "para o utilizador responder as perguntas."
    )
    categoria_atual = _fmt_channel(guild, fdata.get("category_id"))
    embed.add_field(name="Categoria selecionada", value=categoria_atual, inline=False)
    embed.set_footer(
        text=(
            f"Selecione a categoria no menu abaixo  \u2022  "
            f"As alteracoes sao salvas em tempo real  \u2022  "
            f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}"
        ),
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ---------------------------------------------------------------------------
# Embed builder — Embeds (sub-painel)
# ---------------------------------------------------------------------------
def _build_embeds_embed(guild: discord.Guild, fdata: dict) -> discord.Embed:
    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.title = f"{fdata['name']}  \u2014  Embeds do Formulario"
    embed.add_field(
        name="Embed Painel",
        value="A mensagem enviada no canal onde os usuarios clicam para abrir o formulario.",
        inline=False,
    )
    embed.set_footer(
        text=(
            f"{guild.name}  \u2022  "
            f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}"
        ),
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ---------------------------------------------------------------------------
# Embed builders — Perguntas
# ---------------------------------------------------------------------------
def _build_perguntas_embed(guild: discord.Guild, fdata: dict) -> discord.Embed:
    questions: list[dict] = fdata.get("questions", [])
    total = len(questions)
    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.title = f"{fdata['name']}  \u2014  Perguntas do Formulario"

    if not questions:
        embed.description = (
            "Nenhuma pergunta cadastrada.\n"
            "Clique em **Adicionar** para criar a primeira."
        )
    else:
        lines = []
        for i, q in enumerate(questions, 1):
            obrig = "Obrigatoria" if q.get("required", True) else "Opcional"
            timeout = q.get("timeout", 300)
            lines.append(
                f"**{i}. {q['text']}**\n"
                f"*{obrig}  \u2022  Timeout: {timeout}s*"
            )
        embed.description = "\n\n".join(lines)

    embed.add_field(
        name="Total de Perguntas",
        value=f"{total}/{MAX_QUESTIONS}",
        inline=False,
    )
    embed.set_footer(
        text=(
            f"{guild.name}  \u2022  {total}/{MAX_QUESTIONS} perguntas usadas  \u2022  "
            f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}"
        ),
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


def _build_editar_pergunta_embed(guild: discord.Guild, fdata: dict, idx: int) -> discord.Embed:
    questions: list[dict] = fdata.get("questions", [])
    q = questions[idx]
    obrig = "Sim" if q.get("required", True) else "Nao"
    timeout = q.get("timeout", 300)
    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.title = f"{fdata['name']}  \u2014  Editando Pergunta {idx + 1}"
    embed.add_field(name="Texto",       value=q["text"],     inline=False)
    embed.add_field(name="Obrigatoria", value=obrig,         inline=True)
    embed.add_field(name="Timeout",     value=f"{timeout}s", inline=True)
    embed.set_footer(
        text=(
            f"Use os botoes abaixo para editar  \u2022  "
            f"Clique em Salvar para confirmar  \u2022  "
            f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}"
        ),
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ---------------------------------------------------------------------------
# Selects de canal para Configurar Canais
# ---------------------------------------------------------------------------
class LogChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, bot: Any, owner_id: int, fid: str) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.fid = fid
        super().__init__(
            placeholder="Canal de Logs (global — todos os formularios)",
            min_values=1, max_values=1,
            channel_types=[discord.ChannelType.text],
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        channel = self.values[0]
        cfg = _cfg(self.bot, interaction.guild.id)
        cfg["log_channel_id"] = channel.id
        if self.fid in cfg["forms"]:
            cfg["forms"][self.fid]["log_channel_id"] = channel.id
        _save(self.bot)
        fdata = cfg["forms"].get(self.fid, {})
        await interaction.response.edit_message(embed=_build_configurar_canais_embed(interaction.guild, fdata))


class SheetChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, bot: Any, owner_id: int, fid: str) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.fid = fid
        super().__init__(
            placeholder="Canal de Ficha (somente este formulario)",
            min_values=1, max_values=1,
            channel_types=[discord.ChannelType.text],
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        channel = self.values[0]
        cfg = _cfg(self.bot, interaction.guild.id)
        if self.fid in cfg["forms"]:
            cfg["forms"][self.fid]["sheet_channel_id"] = channel.id
        _save(self.bot)
        fdata = cfg["forms"].get(self.fid, {})
        await interaction.response.edit_message(embed=_build_configurar_canais_embed(interaction.guild, fdata))


# ---------------------------------------------------------------------------
# Select de categoria
# ---------------------------------------------------------------------------
class CategoriaSelect(discord.ui.ChannelSelect):
    def __init__(self, bot: Any, owner_id: int, fid: str) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.fid = fid
        super().__init__(
            placeholder="Selecione a categoria onde o canal sera criado",
            min_values=1, max_values=1,
            channel_types=[discord.ChannelType.category],
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        category = self.values[0]
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        fdata["category_id"] = category.id
        _save(self.bot)
        await interaction.response.edit_message(embed=_build_categoria_embed(interaction.guild, fdata))


# ---------------------------------------------------------------------------
# Select de cargos responsaveis
# ---------------------------------------------------------------------------
class CargosResponsaveisSelect(discord.ui.RoleSelect):
    def __init__(self, bot: Any, owner_id: int, fid: str) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.fid = fid
        super().__init__(
            placeholder="Selecione os cargos responsaveis",
            min_values=1, max_values=10,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        current: list[int] = fdata.get("responsible_role_ids", [])
        new_list = list(current)
        for r in self.values:
            if r.id in new_list:
                new_list.remove(r.id)
            else:
                new_list.append(r.id)
        fdata["responsible_role_ids"] = new_list
        _save(self.bot)
        await interaction.response.edit_message(embed=_build_cargos_responsaveis_embed(interaction.guild, fdata))


# ---------------------------------------------------------------------------
# Select de cor do botao
# ---------------------------------------------------------------------------
class BotaoCorSelect(discord.ui.Select):
    def __init__(self, bot: Any, owner_id: int, fid: str) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.fid = fid
        options = [discord.SelectOption(label=nome, value=nome) for nome in _BUTTON_COLORS]
        super().__init__(
            placeholder="Selecione a cor do botao",
            min_values=1, max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        fdata["button_color"] = self.values[0]
        _save(self.bot)
        embed = _build_configurar_botao_embed(interaction.guild, fdata)
        view = ConfigurarBotaoView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)


class EscolherCorView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str) -> None:
        super().__init__(timeout=120)
        self.add_item(BotaoCorSelect(bot, owner_id, fid))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return True


# ---------------------------------------------------------------------------
# Selects de Perguntas — Editar / Remover / Mover
# ---------------------------------------------------------------------------
class EditarPerguntaSelect(discord.ui.Select):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str, questions: list[dict]) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid
        options = [
            discord.SelectOption(
                label=f"{i + 1}. {q['text'][:80]}",
                value=str(i),
                description=f"{'Obrigatoria' if q.get('required', True) else 'Opcional'}  •  Timeout: {q.get('timeout', 300)}s",
            )
            for i, q in enumerate(questions)
        ]
        super().__init__(
            placeholder="Selecione a pergunta para editar",
            min_values=1, max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        idx = int(self.values[0])
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        embed = _build_editar_pergunta_embed(interaction.guild, fdata, idx)
        view = EditarPerguntaDetailView(self.bot, self.owner_id, interaction.guild, self.fid, idx)
        await interaction.response.edit_message(embed=embed, view=view)


class RemoverPerguntaSelect(discord.ui.Select):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str, questions: list[dict]) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid
        options = [
            discord.SelectOption(
                label=f"{i + 1}. {q['text'][:80]}",
                value=str(i),
            )
            for i, q in enumerate(questions)
        ]
        super().__init__(
            placeholder="Selecione a pergunta para remover",
            min_values=1, max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        idx = int(self.values[0])
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        questions: list[dict] = fdata.get("questions", [])
        if idx >= len(questions):
            return await interaction.response.send_message("Pergunta nao encontrada.", ephemeral=True)
        removed = questions.pop(idx)
        fdata["questions"] = questions
        _save(self.bot)
        embed = _build_perguntas_embed(interaction.guild, fdata)
        view = PerguntasView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(
            content=f"Pergunta **{removed['text'][:60]}** removida.",
            embed=embed,
            view=view,
        )


class MoverPerguntaSelect(discord.ui.Select):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str, questions: list[dict]) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid
        options = [
            discord.SelectOption(label=f"{i + 1}. {q['text'][:80]}", value=str(i))
            for i, q in enumerate(questions)
        ]
        super().__init__(
            placeholder="Selecione a pergunta que deseja mover",
            min_values=1, max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        from_idx = int(self.values[0])
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        questions: list[dict] = fdata.get("questions", [])
        embed = discord.Embed(color=0xFFFFFF)
        embed.set_author(
            name=interaction.guild.name,
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        embed.title = f"{fdata['name']}  \u2014  Mover Pergunta"
        embed.description = (
            f"Movendo pergunta **{from_idx + 1}** — {questions[from_idx]['text']}\n"
            "Selecione a nova posicao."
        )
        embed.set_footer(
            text=f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}",
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        view = MoverDestinoView(self.bot, self.owner_id, interaction.guild, self.fid, from_idx, questions)
        await interaction.response.edit_message(embed=embed, view=view)


class MoverDestinoSelect(discord.ui.Select):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str, from_idx: int, questions: list[dict]) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid
        self.from_idx = from_idx
        options = [
            discord.SelectOption(
                label=f"Posicao {i + 1} — {q['text'][:60]}",
                value=str(i),
            )
            for i, q in enumerate(questions)
            if i != from_idx
        ]
        super().__init__(
            placeholder="Selecione a nova posicao",
            min_values=1, max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        to_idx = int(self.values[0])
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        questions: list[dict] = fdata.get("questions", [])
        item = questions.pop(self.from_idx)
        questions.insert(to_idx, item)
        fdata["questions"] = questions
        _save(self.bot)
        embed = _build_perguntas_embed(interaction.guild, fdata)
        view = PerguntasView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(
            content=f"Pergunta movida para a posicao **{to_idx + 1}**.",
            embed=embed,
            view=view,
        )


# ---------------------------------------------------------------------------
# Views de suporte para Perguntas
# ---------------------------------------------------------------------------
class EditarPerguntaSelectView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str, questions: list[dict]) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.fid = fid
        self.add_item(EditarPerguntaSelect(bot, owner_id, guild, fid, questions))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        embed = _build_perguntas_embed(interaction.guild, fdata)
        view = PerguntasView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(content=None, embed=embed, view=view)


class RemoverPerguntaSelectView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str, questions: list[dict]) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.fid = fid
        self.add_item(RemoverPerguntaSelect(bot, owner_id, guild, fid, questions))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        embed = _build_perguntas_embed(interaction.guild, fdata)
        view = PerguntasView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(content=None, embed=embed, view=view)


class MoverDestinoView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str, from_idx: int, questions: list[dict]) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.fid = fid
        self.add_item(MoverDestinoSelect(bot, owner_id, guild, fid, from_idx, questions))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_cancelar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        embed = _build_perguntas_embed(interaction.guild, fdata)
        view = PerguntasView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(content=None, embed=embed, view=view)


# ---------------------------------------------------------------------------
# View — Editar detalhe de uma pergunta
# ---------------------------------------------------------------------------
class EditarPerguntaDetailView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str, idx: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid
        self.idx = idx
        cfg = _cfg(bot, guild.id)
        fdata = cfg["forms"].get(fid, {})
        questions = fdata.get("questions", [])
        if idx < len(questions):
            required = questions[idx].get("required", True)
            self.btn_obrigatoria.label = "Obrigatoria: Sim" if required else "Obrigatoria: Nao"
            self.btn_obrigatoria.style = discord.ButtonStyle.success if required else discord.ButtonStyle.secondary

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    def _fdata(self, guild_id: int) -> dict | None:
        return _cfg(self.bot, guild_id)["forms"].get(self.fid)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=0)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        embed = _build_perguntas_embed(interaction.guild, fdata)
        view = PerguntasView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(content=None, embed=embed, view=view)

    @discord.ui.button(label="Editar Texto", style=discord.ButtonStyle.primary, row=0)
    async def btn_texto(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message(
            "Envia o novo texto para esta pergunta (max 300 caracteres). "
            "Digite **cancelar** para cancelar.",
            ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await self.bot.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            return await interaction.followup.send("Tempo esgotado.", ephemeral=True)

        texto = msg.content.strip()
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        if texto.lower() == "cancelar" or not texto:
            return await interaction.followup.send("Operacao cancelada.", ephemeral=True)

        fdata = self._fdata(interaction.guild.id)
        if not fdata:
            return await interaction.followup.send("Formulario nao encontrado.", ephemeral=True)
        fdata["questions"][self.idx]["text"] = texto[:300]
        _save(self.bot)
        embed = _build_editar_pergunta_embed(interaction.guild, fdata, self.idx)
        view = EditarPerguntaDetailView(self.bot, self.owner_id, interaction.guild, self.fid, self.idx)
        await interaction.edit_original_response(embed=embed, view=view)

    @discord.ui.button(label="Obrigatoria: Sim", style=discord.ButtonStyle.success, row=0)
    async def btn_obrigatoria(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        fdata = self._fdata(interaction.guild.id)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        q = fdata["questions"][self.idx]
        q["required"] = not q.get("required", True)
        _save(self.bot)
        button.label = "Obrigatoria: Sim" if q["required"] else "Obrigatoria: Nao"
        button.style = discord.ButtonStyle.success if q["required"] else discord.ButtonStyle.secondary
        embed = _build_editar_pergunta_embed(interaction.guild, fdata, self.idx)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Editar Timeout", style=discord.ButtonStyle.primary, row=0)
    async def btn_timeout(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message(
            "Envia o timeout em segundos para o utilizador responder (entre 10 e 300). "
            "Digite **pular** para sem limite (padrao: 300s).",
            ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await self.bot.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            return await interaction.followup.send("Tempo esgotado.", ephemeral=True)

        raw = msg.content.strip()
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        if raw.lower() == "pular":
            novo_timeout = 300
        elif raw.isdigit() and 10 <= int(raw) <= 300:
            novo_timeout = int(raw)
        else:
            return await interaction.followup.send(
                "Valor invalido. Use um numero entre 10 e 300, ou 'pular'.", ephemeral=True
            )

        fdata = self._fdata(interaction.guild.id)
        if not fdata:
            return await interaction.followup.send("Formulario nao encontrado.", ephemeral=True)
        fdata["questions"][self.idx]["timeout"] = novo_timeout
        _save(self.bot)
        embed = _build_editar_pergunta_embed(interaction.guild, fdata, self.idx)
        view = EditarPerguntaDetailView(self.bot, self.owner_id, interaction.guild, self.fid, self.idx)
        await interaction.edit_original_response(embed=embed, view=view)

    @discord.ui.button(label="Salvar", style=discord.ButtonStyle.success, row=1)
    async def btn_salvar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        fdata = self._fdata(interaction.guild.id)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        embed = _build_perguntas_embed(interaction.guild, fdata)
        view = PerguntasView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(
            content="Pergunta guardada com sucesso.",
            embed=embed,
            view=view,
        )


# ---------------------------------------------------------------------------
# View confirmar obrigatoriedade ao adicionar pergunta
# ---------------------------------------------------------------------------
class ConfirmarObrigatoriaView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=60)
        self.value: bool | None = None

    @discord.ui.button(label="Sim", style=discord.ButtonStyle.success, row=0)
    async def btn_sim(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.value = True
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="Nao", style=discord.ButtonStyle.secondary, row=0)
    async def btn_nao(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.value = False
        self.stop()
        await interaction.response.defer()


# ---------------------------------------------------------------------------
# View principal de Perguntas
# ---------------------------------------------------------------------------
class PerguntasView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=0)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        embed = _build_form_detail_embed(interaction.guild, self.fid, fdata)
        view = FormDetailView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(content=None, embed=embed, view=view)

    @discord.ui.button(label="Adicionar", style=discord.ButtonStyle.primary, row=0)
    async def btn_adicionar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        questions: list[dict] = fdata.get("questions", [])
        if len(questions) >= MAX_QUESTIONS:
            return await interaction.response.send_message(
                f"Limite de {MAX_QUESTIONS} perguntas atingido.", ephemeral=True
            )

        num = len(questions) + 1

        ask_embed = discord.Embed(color=0xFFFFFF)
        ask_embed.set_author(
            name=interaction.guild.name,
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        ask_embed.title = f"Pergunta {num}"
        ask_embed.description = (
            "Digite o texto da pergunta que o bot vai enviar ao usuario.\n"
            "Digite **cancelar** para cancelar.\n\n"
            "*Ex: qual a sua idade?*"
        )
        ask_embed.set_footer(
            text=f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}",
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        await interaction.response.send_message(embed=ask_embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await self.bot.wait_for("message", check=check, timeout=120)
        except asyncio.TimeoutError:
            return await interaction.followup.send("Tempo esgotado.", ephemeral=True)

        texto = msg.content.strip()
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        if texto.lower() == "cancelar" or not texto:
            return await interaction.followup.send("Operacao cancelada.", ephemeral=True)

        timeout_embed = discord.Embed(color=0xFFFFFF)
        timeout_embed.set_author(
            name=interaction.guild.name,
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        timeout_embed.title = f"Pergunta {num}"
        timeout_embed.description = (
            f"**Texto:** {texto}\n\n"
            "Envia o timeout em segundos para o utilizador responder (entre 10 e 300).\n"
            "Digite **pular** para sem limite (padrao: 300s)."
        )
        timeout_embed.set_footer(
            text=f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}",
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        await interaction.edit_original_response(embed=timeout_embed)

        try:
            msg2 = await self.bot.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            return await interaction.followup.send("Tempo esgotado.", ephemeral=True)

        raw_t = msg2.content.strip()
        try:
            await msg2.delete()
        except discord.HTTPException:
            pass

        if raw_t.lower() == "pular":
            timeout_val = 300
        elif raw_t.isdigit() and 10 <= int(raw_t) <= 300:
            timeout_val = int(raw_t)
        else:
            timeout_val = 300

        obrig_embed = discord.Embed(color=0xFFFFFF)
        obrig_embed.set_author(
            name=interaction.guild.name,
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        obrig_embed.title = f"Pergunta {num}"
        obrig_embed.description = (
            f"**Texto:** {texto}\n\n"
            "Essa pergunta e obrigatoria?\n"
            "Se nao, o usuario podera digitar **pular** ao responder."
        )
        obrig_embed.set_footer(
            text=f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}",
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        obrig_view = ConfirmarObrigatoriaView()
        await interaction.edit_original_response(embed=obrig_embed, view=obrig_view)
        await obrig_view.wait()

        required = obrig_view.value if obrig_view.value is not None else True

        cfg2 = _cfg(self.bot, interaction.guild.id)
        fdata2 = cfg2["forms"].get(self.fid)
        if not fdata2:
            return await interaction.followup.send("Formulario nao encontrado.", ephemeral=True)
        if "questions" not in fdata2:
            fdata2["questions"] = []
        fdata2["questions"].append({
            "text": texto[:300],
            "required": required,
            "timeout": timeout_val,
        })
        _save(self.bot)

        embed = _build_perguntas_embed(interaction.guild, fdata2)
        view = PerguntasView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.edit_original_response(content=None, embed=embed, view=view)

    @discord.ui.button(label="Editar", style=discord.ButtonStyle.primary, row=0)
    async def btn_editar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        questions: list[dict] = fdata.get("questions", [])
        if not questions:
            return await interaction.response.send_message(
                "Nao ha perguntas para editar.", ephemeral=True
            )
        embed = discord.Embed(color=0xFFFFFF)
        embed.set_author(
            name=interaction.guild.name,
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        embed.title = f"{fdata['name']}  \u2014  Editar Pergunta"
        embed.description = "Selecione a pergunta que deseja editar no menu abaixo."
        embed.set_footer(
            text=f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}",
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        view = EditarPerguntaSelectView(self.bot, self.owner_id, interaction.guild, self.fid, questions)
        await interaction.response.edit_message(content=None, embed=embed, view=view)

    @discord.ui.button(label="Remover", style=discord.ButtonStyle.danger, row=0)
    async def btn_remover(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        questions: list[dict] = fdata.get("questions", [])
        if not questions:
            return await interaction.response.send_message(
                "Nao ha perguntas para remover.", ephemeral=True
            )
        embed = discord.Embed(color=0xFFFFFF)
        embed.set_author(
            name=interaction.guild.name,
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        embed.title = f"{fdata['name']}  \u2014  Remover Pergunta"
        embed.description = "Selecione a pergunta que deseja remover no menu abaixo."
        embed.set_footer(
            text=f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}",
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        view = RemoverPerguntaSelectView(self.bot, self.owner_id, interaction.guild, self.fid, questions)
        await interaction.response.edit_message(content=None, embed=embed, view=view)

    @discord.ui.button(label="Mover", style=discord.ButtonStyle.primary, row=0)
    async def btn_mover(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        questions: list[dict] = fdata.get("questions", [])
        if len(questions) < 2:
            return await interaction.response.send_message(
                "Precisas de pelo menos 2 perguntas para mover.", ephemeral=True
            )
        embed = discord.Embed(color=0xFFFFFF)
        embed.set_author(
            name=interaction.guild.name,
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        embed.title = f"{fdata['name']}  \u2014  Mover Pergunta"
        embed.description = "Selecione a pergunta que deseja mover."
        embed.set_footer(
            text=f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}",
            icon_url=interaction.guild.icon.url if interaction.guild.icon else discord.Embed.Empty,
        )
        view = MoverPerguntaView(self.bot, self.owner_id, interaction.guild, self.fid, questions)
        await interaction.response.edit_message(content=None, embed=embed, view=view)


class MoverPerguntaView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str, questions: list[dict]) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.fid = fid
        self.add_item(MoverPerguntaSelect(bot, owner_id, guild, fid, questions))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_cancelar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        embed = _build_perguntas_embed(interaction.guild, fdata)
        view = PerguntasView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(content=None, embed=embed, view=view)


# ---------------------------------------------------------------------------
# Embed builder — Aprovacao
# ---------------------------------------------------------------------------
_APPROVAL_MODES = {
    "dar_cargos": "Dar Cargos",
    "abrir_ticket": "Abrir Ticket",
}
_APPROVAL_MODE_DEFAULT = "dar_cargos"


def _build_aprovacao_embed(guild: discord.Guild, fdata: dict) -> discord.Embed:
    mode_key = fdata.get("approval_mode", _APPROVAL_MODE_DEFAULT)
    mode_label = _APPROVAL_MODES.get(mode_key, "Dar Cargos")

    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.title = f"{fdata['name']}  —  Configurar Aprovacao"
    embed.description = (
        "Selecione o modo de aprovacao que sera usado quando um "
        "revisor aprovar a ficha de um membro."
    )
    embed.add_field(
        name="Modo atual",
        value=f"**{mode_label}**",
        inline=False,
    )
    embed.add_field(
        name="Dar Cargos",
        value="Ao aprovar, o bot adiciona e/ou remove cargos do membro automaticamente.",
        inline=False,
    )
    embed.add_field(
        name="Abrir Ticket",
        value="Ao aprovar, o bot cria um ticket vinculado a ficha para continuar o processo.",
        inline=False,
    )
    embed.set_footer(
        text=(
            f"Selecione o modo de aprovacao no menu abaixo  •  "
            f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}"
        ),
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


def _build_dar_cargos_embed(guild: discord.Guild, fdata: dict) -> discord.Embed:
    roles_add: list[int] = fdata.get("approval_roles_add", [])
    roles_remove: list[int] = fdata.get("approval_roles_remove", [])

    def _role_list(ids: list[int]) -> str:
        if not ids:
            return "Nenhum"
        mentions = [guild.get_role(r).mention for r in ids if guild.get_role(r)]
        return ", ".join(mentions) if mentions else "Nenhum"

    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.title = f"{fdata['name']}  —  Dar Cargos"
    embed.description = (
        "Configure os cargos que serao dados/removidos quando uma ficha for aprovada. "
        "Selecione nos menus abaixo e clique em **Salvar**. "
        "Os menus que voce nao alterar serao preservados com os valores atuais."
    )
    embed.add_field(name="Cargos atuais a adicionar", value=_role_list(roles_add), inline=True)
    embed.add_field(name="Cargos atuais a remover", value=_role_list(roles_remove), inline=True)
    embed.set_footer(
        text=f"{guild.name}  •  Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


class DarCargosAddSelect(discord.ui.RoleSelect):
    def __init__(self, bot: Any, owner_id: int, fid: str) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.fid = fid
        super().__init__(
            placeholder="Cargos a ADICIONAR ao aprovar",
            min_values=0, max_values=10,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        fdata["approval_roles_add"] = [r.id for r in self.values]
        _save(self.bot)
        embed = _build_dar_cargos_embed(interaction.guild, fdata)
        await interaction.response.edit_message(embed=embed)


class DarCargosRemoveSelect(discord.ui.RoleSelect):
    def __init__(self, bot: Any, owner_id: int, fid: str) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.fid = fid
        super().__init__(
            placeholder="Cargos a REMOVER ao aprovar",
            min_values=0, max_values=10,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        fdata["approval_roles_remove"] = [r.id for r in self.values]
        _save(self.bot)
        embed = _build_dar_cargos_embed(interaction.guild, fdata)
        await interaction.response.edit_message(embed=embed)


class DarCargosView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid
        self.add_item(DarCargosAddSelect(bot, owner_id, fid))
        self.add_item(DarCargosRemoveSelect(bot, owner_id, fid))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Salvar", style=discord.ButtonStyle.success, row=2)
    async def btn_salvar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        embed = _build_aprovacao_embed(interaction.guild, fdata)
        view = AprovacaoView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Pular", style=discord.ButtonStyle.secondary, row=2)
    async def btn_pular(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        embed = _build_aprovacao_embed(interaction.guild, fdata)
        view = AprovacaoView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)


class AprovacaoModeSelect(discord.ui.Select):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str, current_mode: str) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid
        options = [
            discord.SelectOption(
                label="Dar Cargos",
                value="dar_cargos",
                description="O bot adiciona e/ou remove cargos do membro automaticamente.",
                default=(current_mode == "dar_cargos"),
            ),
            discord.SelectOption(
                label="Abrir Ticket",
                value="abrir_ticket",
                description="O bot cria um ticket vinculado a ficha para continuar o processo.",
                default=(current_mode == "abrir_ticket"),
            ),
        ]
        super().__init__(
            placeholder="Selecione o modo de aprovacao",
            min_values=1, max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        fdata["approval_mode"] = self.values[0]
        _save(self.bot)
        if self.values[0] == "dar_cargos":
            embed = _build_dar_cargos_embed(interaction.guild, fdata)
            view = DarCargosView(self.bot, self.owner_id, interaction.guild, self.fid)
        else:
            embed = _build_aprovacao_embed(interaction.guild, fdata)
            view = AprovacaoView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)


class AprovacaoView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid
        cfg = _cfg(bot, guild.id)
        fdata = cfg["forms"].get(fid, {})
        current_mode = fdata.get("approval_mode", _APPROVAL_MODE_DEFAULT)
        self.add_item(AprovacaoModeSelect(bot, owner_id, guild, fid, current_mode))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid, {})
        embed = _build_form_detail_embed(interaction.guild, self.fid, fdata)
        view = FormDetailView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)


class CategoriaView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid
        self.add_item(CategoriaSelect(bot, owner_id, fid))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid, {})
        embed = _build_form_detail_embed(interaction.guild, self.fid, fdata)
        view = FormDetailView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)


class ConfigurarBotaoView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=0)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid, {})
        embed = _build_form_detail_embed(interaction.guild, self.fid, fdata)
        view = FormDetailView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Editar Label", style=discord.ButtonStyle.primary, row=0)
    async def btn_editar_label(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message(
            "Envia o novo label para o botao (maximo 80 caracteres).", ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await self.bot.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            return await interaction.followup.send("Tempo esgotado.", ephemeral=True)

        novo_label = msg.content.strip()[:80]
        try:
            await msg.delete()
        except discord.HTTPException:
            pass
        if not novo_label:
            return await interaction.followup.send("Label invalido.", ephemeral=True)

        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.followup.send("Formulario nao encontrado.", ephemeral=True)
        fdata["button_label"] = novo_label
        _save(self.bot)
        embed = _build_configurar_botao_embed(interaction.guild, fdata)
        view = ConfigurarBotaoView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.edit_original_response(embed=embed, view=view)

    @discord.ui.button(label="Editar Emoji", style=discord.ButtonStyle.primary, row=0)
    async def btn_editar_emoji(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message(
            "Envia o emoji para o botao (ou 'nenhum' para remover).", ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await self.bot.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            return await interaction.followup.send("Tempo esgotado.", ephemeral=True)

        raw = msg.content.strip()
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        novo_emoji = None if raw.lower() == "nenhum" else raw[:64]
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid)
        if not fdata:
            return await interaction.followup.send("Formulario nao encontrado.", ephemeral=True)
        fdata["button_emoji"] = novo_emoji
        _save(self.bot)
        embed = _build_configurar_botao_embed(interaction.guild, fdata)
        view = ConfigurarBotaoView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.edit_original_response(embed=embed, view=view)

    @discord.ui.button(label="Editar Cor", style=discord.ButtonStyle.primary, row=0)
    async def btn_editar_cor(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        embed = _build_configurar_botao_embed(interaction.guild, fdata)
        view = EscolherCorView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Salvar", style=discord.ButtonStyle.success, row=0)
    async def btn_salvar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        label = fdata.get("button_label") or "Abrir Formulario"
        cor   = fdata.get("button_color") or _BUTTON_COLORS_DEFAULT
        await interaction.response.send_message(
            f"Botao guardado: label **{label}**, cor **{cor}**.", ephemeral=True,
        )


class CargosResponsaveisView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid
        self.add_item(CargosResponsaveisSelect(bot, owner_id, fid))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid, {})
        embed = _build_form_detail_embed(interaction.guild, self.fid, fdata)
        view = FormDetailView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)


class ConfigurarCanaisView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid
        self.add_item(LogChannelSelect(bot, owner_id, fid))
        self.add_item(SheetChannelSelect(bot, owner_id, fid))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=2)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid, {})
        embed = _build_form_detail_embed(interaction.guild, self.fid, fdata)
        view = FormDetailView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)


# ---------------------------------------------------------------------------
# View — Embeds do Formulario
# ---------------------------------------------------------------------------
class EmbedsView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Embed Painel", style=discord.ButtonStyle.secondary, row=0)
    async def btn_embed_painel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid)
        if not fdata:
            return await interaction.followup.send("Formulario nao encontrado.", ephemeral=True)
        await _open_embed_painel_v2(interaction, self.bot, self.owner_id, interaction.guild, self.fid, fdata)

    @discord.ui.button(label="Enviar Painel", style=discord.ButtonStyle.primary, row=0)
    async def btn_enviar_painel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid)
        if not fdata:
            return await interaction.followup.send("Formulario nao encontrado.", ephemeral=True)

        ep_cfg = fdata.get("embed_painel")
        if not ep_cfg or not ep_cfg.get("blocks"):
            return await interaction.followup.send(
                "O Embed Painel ainda nao foi configurado. "
                "Use o botao **Embed Painel** para configurar antes de enviar.",
                ephemeral=True,
            )

        channel_id = fdata.get("channel_id")
        if not channel_id:
            return await interaction.followup.send(
                "Canal do formulario nao definido.", ephemeral=True
            )
        channel = interaction.guild.get_channel(channel_id)
        if not channel or not isinstance(channel, discord.TextChannel):
            return await interaction.followup.send(
                "Canal do formulario nao encontrado ou invalido.", ephemeral=True
            )

        preview_inner = _ep_build_v2_components(ep_cfg)
        color = ep_cfg.get("color")

        form_btn_label   = fdata.get("button_label") or "Abrir Formulario"
        form_btn_emoji   = fdata.get("button_emoji") or None
        form_btn_cor_key = fdata.get("button_color") or _BUTTON_COLORS_DEFAULT
        form_btn_style_id = {
            discord.ButtonStyle.primary:   1,
            discord.ButtonStyle.secondary: 2,
            discord.ButtonStyle.success:   3,
            discord.ButtonStyle.danger:    4,
        }.get(_BUTTON_COLORS.get(form_btn_cor_key, discord.ButtonStyle.primary), 1)

        form_btn_component: dict = {
            "type":      2,
            "style":     form_btn_style_id,
            "label":     form_btn_label,
            "custom_id": f"formulario_abrir_{self.fid}",
        }
        if form_btn_emoji:
            form_btn_component["emoji"] = {"name": form_btn_emoji}

        form_btn_row = {"type": 1, "components": [form_btn_component]}

        container: dict = {"type": 17, "components": preview_inner}
        if color is not None:
            container["accent_color"] = color

        payload = {
            "components":  [container, form_btn_row],
            "flags":       1 << 15,
            "embeds":      [],
            "attachments": [],
            "content":     "",
        }

        route = Route(
            "POST",
            "/channels/{channel_id}/messages",
            channel_id=channel.id,
        )
        try:
            data = await interaction.client.http.request(route, json=payload)
            msg_id = int(data["id"])
            pub_view = PainelPublicoView(self.bot, self.fid)
            interaction.client.add_view(pub_view, message_id=msg_id)
            await interaction.followup.send(
                f"Painel enviado com sucesso em {channel.mention}.", ephemeral=True
            )
        except discord.HTTPException as e:
            await interaction.followup.send(
                f"Erro ao enviar o painel: {e}", ephemeral=True
            )


# ===========================================================================
# EMBED PAINEL V2
# ===========================================================================

_EMBED_PAINEL_EMPTY_DESC = (
    "Ainda nao ha nenhum bloco.\n"
    "Use os **menus de selecao** para montar o embed do painel."
)

_EMBED_PAINEL_BLOCK_TYPE_LABELS = {
    "section":   "Texto / Secao",
    "gallery":   "Galeria",
    "separator": "Separador",
}


async def _ep_http_post_followup(interaction: discord.Interaction, payload: dict) -> dict | None:
    route = Route(
        "POST",
        "/webhooks/{application_id}/{token}",
        application_id=interaction.application_id,
        token=interaction.token,
    )
    try:
        return await interaction.client.http.request(route, json=payload)
    except discord.HTTPException:
        return None


async def _ep_http_patch_followup(interaction: discord.Interaction, message_id: int, payload: dict) -> None:
    route = Route(
        "PATCH",
        "/webhooks/{application_id}/{token}/messages/{message_id}",
        application_id=interaction.application_id,
        token=interaction.token,
        message_id=message_id,
    )
    try:
        await interaction.client.http.request(route, json=payload)
    except discord.HTTPException:
        pass


def _ep_build_v2_components(ep_cfg: dict) -> list:
    blocks = ep_cfg.get("blocks", [])
    header_galleries = [b for b in blocks if b.get("type") == "gallery" and b.get("position", "header") == "header"]
    footer_galleries = [b for b in blocks if b.get("type") == "gallery" and b.get("position") == "footer"]
    middle_blocks    = [b for b in blocks if b.get("type") != "gallery"]

    comps: list = []

    for block in header_galleries:
        images = block.get("images", [])
        if images:
            comps.append({"type": 12, "items": [{"media": {"url": u}} for u in images[:10]]})

    for block in middle_blocks:
        btype = block.get("type")
        if btype == "section":
            text      = block.get("text", "")
            btn_label = block.get("button_label", "").strip()
            btn_url   = block.get("button_url", "").strip()
            image_url = block.get("image_url", "").strip()
            if image_url:
                comps.append({"type": 12, "items": [{"media": {"url": image_url}}]})
            if btn_label and btn_url:
                comps.append({
                    "type": 9,
                    "components": [{"type": 10, "content": text}],
                    "accessory": {"type": 2, "style": 5, "label": btn_label, "url": btn_url},
                })
            else:
                comps.append({"type": 10, "content": text})
        elif btype == "separator":
            comps.append({
                "type":    14,
                "divider": block.get("has_line", False),
                "spacing": block.get("spacing", 1),
            })

    for block in footer_galleries:
        images = block.get("images", [])
        if images:
            comps.append({"type": 12, "items": [{"media": {"url": u}} for u in images[:10]]})

    return comps


def _ep_builder_payload(ep_cfg: dict, builder_view: discord.ui.View, fdata: dict) -> dict:
    preview_inner = _ep_build_v2_components(ep_cfg)
    color         = ep_cfg.get("color")

    form_btn_label    = fdata.get("button_label") or "Abrir Formulario"
    form_btn_emoji    = fdata.get("button_emoji") or None
    form_btn_cor_key  = fdata.get("button_color") or _BUTTON_COLORS_DEFAULT
    form_btn_style_id = {
        discord.ButtonStyle.primary:   1,
        discord.ButtonStyle.secondary: 2,
        discord.ButtonStyle.success:   3,
        discord.ButtonStyle.danger:    4,
    }.get(_BUTTON_COLORS.get(form_btn_cor_key, discord.ButtonStyle.primary), 1)

    form_btn_component: dict = {
        "type":      2,
        "style":     form_btn_style_id,
        "label":     form_btn_label,
        "custom_id": "formulario_preview_btn_disabled",
        "disabled":  True,
    }
    if form_btn_emoji:
        form_btn_component["emoji"] = {"name": form_btn_emoji}

    form_btn_row = {"type": 1, "components": [form_btn_component]}

    if preview_inner:
        container: dict = {"type": 17, "components": preview_inner}
    else:
        container = {
            "type": 17,
            "components": [
                {"type": 10, "content": "## Preview do Embed Painel"},
                {"type": 14, "divider": False, "spacing": 1},
                {"type": 10, "content": _EMBED_PAINEL_EMPTY_DESC},
            ],
        }

    if color is not None:
        container["accent_color"] = color

    outer: list = [container, form_btn_row, {"type": 14, "divider": True, "spacing": 1}]
    outer.extend(builder_view.to_components())

    return {
        "components":  outer,
        "flags":       1 << 15,
        "embeds":      [],
        "attachments": [],
        "content":     "",
    }


class EpSeparatorTipoSelect(discord.ui.Select):
    def __init__(self, sep_view: "EpSeparatorView") -> None:
        self.sep_view = sep_view
        options = [
            discord.SelectOption(label="Com linha",  value="com_linha",  description="Adiciona uma linha divisoria visivel",     default=sep_view._has_line is True),
            discord.SelectOption(label="Sem linha",  value="sem_linha",  description="Apenas espacamento, sem linha visivel",    default=sep_view._has_line is False),
        ]
        super().__init__(placeholder="Escolha o tipo do separador", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        self.sep_view._has_line = (self.values[0] == "com_linha")
        await interaction.response.defer()
        await self.sep_view._refresh(interaction)


class EpSeparatorEspacoSelect(discord.ui.Select):
    def __init__(self, sep_view: "EpSeparatorView") -> None:
        self.sep_view = sep_view
        options = [
            discord.SelectOption(label="Pequeno", value="1", description="Espacamento reduzido entre blocos", default=sep_view._spacing == 1),
            discord.SelectOption(label="Grande",  value="2", description="Espacamento amplo entre blocos",   default=sep_view._spacing == 2),
        ]
        super().__init__(placeholder="Escolha o tamanho do espacamento", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        self.sep_view._spacing = int(self.values[0])
        await interaction.response.defer()
        await self.sep_view._refresh(interaction)


class EpSeparatorConfirmButton(discord.ui.Button):
    def __init__(self, sep_view: "EpSeparatorView") -> None:
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)
        self.sep_view = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.sep_view._has_line is None:
            return await interaction.response.send_message("Escolhe o **Tipo** antes de confirmar.", ephemeral=True)
        block  = {"type": "separator", "has_line": self.sep_view._has_line, "spacing": self.sep_view._spacing}
        blocks = self.sep_view.ep_builder.ep_cfg.setdefault("blocks", [])
        idx    = self.sep_view.edit_index
        if idx is not None and 0 <= idx < len(blocks):
            blocks[idx] = block
        else:
            blocks.append(block)
        try:
            await interaction.response.defer()
            await interaction.delete_original_response()
        except discord.HTTPException:
            pass
        await _ep_patch_builder(interaction, self.sep_view.ep_builder)


class EpSeparatorCancelButton(discord.ui.Button):
    def __init__(self, sep_view: "EpSeparatorView") -> None:
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=2)
        self.sep_view = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            await interaction.response.defer()
            await interaction.delete_original_response()
        except discord.HTTPException:
            pass


class EpSeparatorView(discord.ui.View):
    def __init__(self, ep_builder: "EmbedPainelBuilderView", *, edit_index: int | None = None) -> None:
        super().__init__(timeout=120)
        self.ep_builder  = ep_builder
        self.edit_index  = edit_index
        self._sep_msg_id: int | None = None
        if edit_index is not None:
            block          = ep_builder.ep_cfg["blocks"][edit_index]
            self._has_line = block.get("has_line", False)
            self._spacing  = block.get("spacing", 1)
        else:
            self._has_line = None
            self._spacing  = 1
        self._build_items()

    def _build_items(self) -> None:
        self.clear_items()
        self.add_item(EpSeparatorTipoSelect(self))
        self.add_item(EpSeparatorEspacoSelect(self))
        self.add_item(EpSeparatorConfirmButton(self))
        self.add_item(EpSeparatorCancelButton(self))

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._build_items()
        try:
            await interaction.edit_original_response(
                content="### Configurar Separador\nEscolha o tipo e o espacamento do separador.",
                view=self,
            )
            if self._sep_msg_id:
                interaction.client._connection.store_view(self, self._sep_msg_id)
        except discord.HTTPException:
            pass


async def _ep_open_separator_view(interaction: discord.Interaction, ep_builder: "EmbedPainelBuilderView", edit_index: int | None = None) -> None:
    sep_view = EpSeparatorView(ep_builder, edit_index=edit_index)
    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True)
    try:
        msg = await interaction.followup.send(
            content="### Configurar Separador\nEscolha o tipo e o espacamento do separador.",
            view=sep_view,
            ephemeral=True,
            wait=True,
        )
        sep_view._sep_msg_id = msg.id
        interaction.client._connection.store_view(sep_view, msg.id)
    except discord.HTTPException as e:
        await interaction.followup.send(f"Nao foi possivel abrir o configurador do separador. ({e})", ephemeral=True)


class EpSectionModal(discord.ui.Modal, title="Adicionar Texto / Secao"):
    image_url    = discord.ui.TextInput(label="URL da imagem (opcional)",            style=discord.TextStyle.short,     required=False, max_length=512,  placeholder="https://exemplo.com/banner.png")
    text         = discord.ui.TextInput(label="Texto (suporta markdown do Discord)", style=discord.TextStyle.paragraph, required=True,  max_length=2000, placeholder="Texto principal do painel...")
    button_label = discord.ui.TextInput(label="Texto do botao (opcional)",           style=discord.TextStyle.short,     required=False, max_length=80,   placeholder="Ex: Saiba mais")
    button_url   = discord.ui.TextInput(label="URL do botao (opcional)",             style=discord.TextStyle.short,     required=False, max_length=512,  placeholder="https://exemplo.com")

    def __init__(self, ep_builder: "EmbedPainelBuilderView", *, edit_index: int | None = None) -> None:
        super().__init__()
        self.ep_builder = ep_builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = ep_builder.ep_cfg["blocks"][edit_index]
            self.image_url.default    = b.get("image_url", "")
            self.text.default         = b.get("text", "")
            self.button_label.default = b.get("button_label", "")
            self.button_url.default   = b.get("button_url", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        block  = {"type": "section", "image_url": self.image_url.value.strip(), "text": self.text.value, "button_label": self.button_label.value.strip(), "button_url": self.button_url.value.strip()}
        blocks = self.ep_builder.ep_cfg.setdefault("blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _ep_patch_builder(interaction, self.ep_builder)


class EpGalleryModal(discord.ui.Modal, title="Galeria de Imagens"):
    links   = discord.ui.TextInput(label="Links de imagens (opcional)",           style=discord.TextStyle.paragraph, required=False, max_length=4000, placeholder="https://exemplo.com/imagem1.png\nhttps://exemplo.com/imagem2.png")
    posicao = discord.ui.TextInput(label="Posicao da imagem [topo / rodape]",     style=discord.TextStyle.short,     required=True,  max_length=10,   placeholder="topo  ou  rodape", default="topo")

    def __init__(self, ep_builder: "EmbedPainelBuilderView", *, edit_index: int | None = None) -> None:
        super().__init__()
        self.ep_builder = ep_builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = ep_builder.ep_cfg["blocks"][edit_index]
            imgs  = block.get("images", [])
            if imgs:
                self.links.default = "\n".join(imgs[:10])
            self.posicao.default = "topo" if block.get("position", "header") == "header" else "rodape"

    @staticmethod
    def _parse_position(raw: str) -> str:
        val = raw.strip().lower()
        if val in ("topo", "header", "t", "h", "1", "top", "acima"):
            return "header"
        return "footer"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        urls = [u.strip() for u in (self.links.value or "").strip().splitlines() if u.strip()][:10]
        if not urls:
            return await interaction.response.send_message("Nenhum link valido foi fornecido.", ephemeral=True)
        position = self._parse_position(self.posicao.value)
        block    = {"type": "gallery", "images": urls, "position": position}
        blocks   = self.ep_builder.ep_cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _ep_patch_builder(interaction, self.ep_builder)


class EpColorModal(discord.ui.Modal, title="Definir Cor da Borda"):
    hex_color = discord.ui.TextInput(label="Cor em hexadecimal (sem #)", placeholder="Ex: 2ECC71", max_length=7, required=True)

    def __init__(self, ep_builder: "EmbedPainelBuilderView") -> None:
        super().__init__()
        self.ep_builder       = ep_builder
        self.hex_color.default = hex(ep_builder.ep_cfg.get("color", 0x2ECC71))[2:].upper()

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.hex_color.value.strip().lstrip("#")
        try:
            color = int(raw, 16)
        except ValueError:
            return await interaction.response.send_message("Cor invalida. Use formato hexadecimal sem #, ex: `2ECC71`.", ephemeral=True)
        self.ep_builder.ep_cfg["color"] = color
        await _ep_patch_builder(interaction, self.ep_builder)


class EpAddItemSelect(discord.ui.Select):
    def __init__(self, ep_builder: "EmbedPainelBuilderView") -> None:
        self.ep_builder = ep_builder
        options = [
            discord.SelectOption(label="Texto / Secao", value="section",   description="Texto a esquerda com botao de link opcional"),
            discord.SelectOption(label="Galeria",       value="gallery",   description="Imagem grande acima ou abaixo do texto"),
            discord.SelectOption(label="Separador",     value="separator", description="Linha ou espaco entre blocos"),
            discord.SelectOption(label="Resetar Tudo",  value="reset",     description="Remove todos os blocos configurados"),
        ]
        super().__init__(placeholder="Adicionar item", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        btype = self.values[0]
        if btype == "reset":
            if not interaction.response.is_done():
                await interaction.response.defer()
            self.ep_builder.ep_cfg["blocks"] = []
            await _ep_patch_builder(interaction, self.ep_builder)
        elif btype == "section":
            await interaction.response.send_modal(EpSectionModal(self.ep_builder))
        elif btype == "separator":
            await _ep_open_separator_view(interaction, self.ep_builder)
        elif btype == "gallery":
            await interaction.response.send_modal(EpGalleryModal(self.ep_builder))


class EpEditItemSelect(discord.ui.Select):
    def __init__(self, ep_builder: "EmbedPainelBuilderView") -> None:
        self.ep_builder = ep_builder
        blocks  = ep_builder.ep_cfg.get("blocks", [])
        options = []
        for i, block in enumerate(blocks):
            btype = block.get("type", "")
            label = _EMBED_PAINEL_BLOCK_TYPE_LABELS.get(btype, btype)
            if btype == "section":
                has_img = "img" if block.get("image_url", "").strip() else ""
                txt     = (block.get("text", "") or "-")[:35]
                preview = f"{has_img} {txt}".strip() if has_img else txt
            elif btype == "gallery":
                n   = len(block.get("images", []))
                pos = "topo" if block.get("position", "header") == "header" else "rodape"
                preview = f"{n} imagem(ns) - {pos}"
            elif btype == "separator":
                preview = "com linha" if block.get("has_line") else "sem linha"
            else:
                preview = ""
            options.append(discord.SelectOption(label=f"[{i + 1}] {label}", value=str(i), description=(preview[:50] if preview else "Clica para editar")))

        disabled = not options
        if disabled:
            options = [discord.SelectOption(label="Nenhum item adicionado", value="_none")]

        super().__init__(placeholder="Editar item", options=options, disabled=disabled, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.values[0] == "_none":
            return await interaction.response.defer()
        idx   = int(self.values[0])
        block = self.ep_builder.ep_cfg["blocks"][idx]
        btype = block.get("type")
        if btype == "section":
            await interaction.response.send_modal(EpSectionModal(self.ep_builder, edit_index=idx))
        elif btype == "separator":
            await _ep_open_separator_view(interaction, self.ep_builder, edit_index=idx)
        elif btype == "gallery":
            await interaction.response.send_modal(EpGalleryModal(self.ep_builder, edit_index=idx))
        else:
            await interaction.response.defer()


class EmbedPainelBuilderView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str, fdata: dict, ep_cfg: dict | None = None) -> None:
        super().__init__(timeout=600)
        self.bot        = bot
        self.owner_id   = owner_id
        self.guild      = guild
        self.fid        = fid
        self.fdata      = fdata
        self.ep_cfg     = ep_cfg or {"color": 0x2ECC71, "blocks": []}
        self.message_id: int | None = None
        self._add_items()

    def _add_items(self) -> None:
        self.add_item(EpAddItemSelect(self))
        self.add_item(EpEditItemSelect(self))
        self.add_item(_EpColorButton(self))
        self.add_item(_EpSaveButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()


class _EpColorButton(discord.ui.Button):
    def __init__(self, ep_builder: EmbedPainelBuilderView) -> None:
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.ep_builder = ep_builder

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(EpColorModal(self.ep_builder))


class _EpSaveButton(discord.ui.Button):
    def __init__(self, ep_builder: EmbedPainelBuilderView) -> None:
        super().__init__(label="Salvar", style=discord.ButtonStyle.success, row=2)
        self.ep_builder = ep_builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            await interaction.response.defer()
        blocks = self.ep_builder.ep_cfg.get("blocks", [])
        if not blocks:
            if self.ep_builder.message_id:
                await _ep_http_patch_followup(interaction, self.ep_builder.message_id, {
                    "components": [{"type": 10, "content": "Adiciona pelo menos um bloco antes de salvar."}],
                    "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
                })
            else:
                await interaction.followup.send("Adiciona pelo menos um bloco antes de salvar.", ephemeral=True)
            return

        cfg = _cfg(self.ep_builder.bot, self.ep_builder.guild.id)
        fdata = cfg["forms"].get(self.ep_builder.fid)
        if fdata is not None:
            fdata["embed_painel"] = self.ep_builder.ep_cfg
            _save(self.ep_builder.bot)

        if self.ep_builder.message_id:
            await _ep_http_patch_followup(interaction, self.ep_builder.message_id, {
                "components": [{"type": 10, "content": "**Embed Painel guardado com sucesso!**"}],
                "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
            })
        else:
            await interaction.followup.send("Embed Painel guardado!", ephemeral=True)


async def _ep_patch_builder(interaction: discord.Interaction, ep_builder: EmbedPainelBuilderView) -> None:
    ep_builder.rebuild()
    cfg = _cfg(ep_builder.bot, ep_builder.guild.id)
    fresh_fdata = cfg["forms"].get(ep_builder.fid, ep_builder.fdata)
    ep_builder.fdata = fresh_fdata

    payload = _ep_builder_payload(ep_builder.ep_cfg, ep_builder, fresh_fdata)
    if not interaction.response.is_done():
        await interaction.response.defer()
    if ep_builder.message_id:
        await _ep_http_patch_followup(interaction, ep_builder.message_id, payload)
        try:
            interaction.client._connection.store_view(ep_builder, ep_builder.message_id)
        except Exception:
            pass


async def _open_embed_painel_v2(
    interaction: discord.Interaction,
    bot: Any,
    owner_id: int,
    guild: discord.Guild,
    fid: str,
    fdata: dict,
) -> None:
    ep_cfg_saved = fdata.get("embed_painel", None)
    ep_builder   = EmbedPainelBuilderView(bot, owner_id, guild, fid, fdata, ep_cfg=ep_cfg_saved)
    payload      = _ep_builder_payload(ep_builder.ep_cfg, ep_builder, fdata)

    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True)

    data = await _ep_http_post_followup(interaction, payload)
    if data and data.get("id"):
        try:
            msg_id             = int(data["id"])
            ep_builder.message_id = msg_id
            interaction.client._connection.store_view(ep_builder, msg_id)
        except (KeyError, ValueError):
            pass
    else:
        await interaction.followup.send("Nao foi possivel abrir o builder do embed painel. Tente novamente.", ephemeral=True)


# ===========================================================================
# FIM DO EMBED PAINEL V2
# ===========================================================================


# ---------------------------------------------------------------------------
# Lock por utilizador
# ---------------------------------------------------------------------------
_formulario_locks: dict[int, asyncio.Lock] = {}

def _get_user_lock(user_id: int) -> asyncio.Lock:
    if user_id not in _formulario_locks:
        _formulario_locks[user_id] = asyncio.Lock()
    return _formulario_locks[user_id]


# ---------------------------------------------------------------------------
# Embed de REVISAO (canal de ficha) — navegar pelas respostas antes da decisao
# Botoes: Anterior | Reprovar | Aprovar | Proximo
# ---------------------------------------------------------------------------
def _build_ficha_revisao_embed(
    guild: discord.Guild,
    user: discord.Member | discord.User,
    fdata: dict,
    respostas: list[dict],
    idx: int,
) -> discord.Embed:
    total = len(respostas)
    r = respostas[idx]

    embed = discord.Embed(
        color=0xFFFFFF,
        description=f"\n{user.mention} preencheu o formulario **{fdata.get('name', '')}**.\n",
    )
    embed.set_author(
        name=f"{user.display_name} ({user.id})",
        icon_url=user.display_avatar.url,
    )
    embed.set_thumbnail(url=user.display_avatar.url)
    embed.title = f"Pergunta {idx + 1}"

    embed.add_field(
        name="Pergunta",
        value=f"```{r['pergunta']}```",
        inline=False,
    )

    if r.get("pulada"):
        resposta_val = "Pergunta ignorada pelo usuario."
    elif not r.get("resposta"):
        resposta_val = "Sem resposta"
    else:
        resposta_val = r["resposta"]

    embed.add_field(
        name="Resposta",
        value=f"```{resposta_val}```",
        inline=False,
    )

    embed.set_footer(
        text=(
            f"{idx + 1}/{total}  \u2022  {guild.name}  \u2022  "
            f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}"
        ),
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ---------------------------------------------------------------------------
# Embed de LOG APROVACAO (canal de logs global) — resumo pos-decisao
# ---------------------------------------------------------------------------
def _build_log_aprovado_embed(
    guild: discord.Guild,
    user: discord.Member | discord.User,
    aprovado_por: discord.Member | discord.User,
    fdata: dict,
    roles_added: list[discord.Role],
    roles_removed: list[discord.Role],
) -> discord.Embed:
    embed = discord.Embed(color=0x57F287)
    embed.set_author(
        name=f"{user.name} ({user.id})",
        icon_url=user.display_avatar.url,
    )
    embed.title = "Formulario Aprovado"
    embed.add_field(
        name="Usuario",
        value=f"{user.mention}\n(`{user.id}`)",
        inline=True,
    )
    embed.add_field(
        name="Aprovado por",
        value=f"{aprovado_por.mention}\n(`{aprovado_por.id}`)",
        inline=True,
    )
    embed.add_field(
        name="Formulario",
        value=fdata.get("name", "N/A"),
        inline=True,
    )
    added_str   = " ".join(r.mention for r in roles_added)   if roles_added   else "Nenhum"
    removed_str = " ".join(r.mention for r in roles_removed) if roles_removed else "Nenhum"
    embed.add_field(name="Cargos Adicionados", value=added_str,   inline=True)
    embed.add_field(name="Cargos Removidos",   value=removed_str, inline=True)
    embed.set_footer(
        text=(
            f"{guild.name}  \u2022  "
            f"{datetime.now(timezone.utc).strftime('%d/%m/%Y %H:%M')}"
        ),
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ---------------------------------------------------------------------------
# Embed de LOG REPROVACAO (canal de logs global) — resumo pos-decisao
# ---------------------------------------------------------------------------
def _build_log_reprovado_embed(
    guild: discord.Guild,
    user: discord.Member | discord.User,
    reprovado_por: discord.Member | discord.User,
    fdata: dict,
) -> discord.Embed:
    embed = discord.Embed(color=0xED4245)
    embed.set_author(
        name=f"{user.name} ({user.id})",
        icon_url=user.display_avatar.url,
    )
    embed.title = "Formulario Reprovado"
    embed.add_field(
        name="Usuario",
        value=f"{user.mention}\n(`{user.id}`)",
        inline=True,
    )
    embed.add_field(
        name="Reprovado por",
        value=f"{reprovado_por.mention}\n(`{reprovado_por.id}`)",
        inline=True,
    )
    embed.add_field(
        name="Formulario",
        value=fdata.get("name", "N/A"),
        inline=True,
    )
    embed.set_footer(
        text=(
            f"{guild.name}  \u2022  "
            f"{datetime.now(timezone.utc).strftime('%d/%m/%Y %H:%M')}"
        ),
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ---------------------------------------------------------------------------
# Embed de FICHA APROVADA (canal de ficha) — navegacao completa pos-aprovacao
# ---------------------------------------------------------------------------
def _build_ficha_aprovada_embed(
    guild: discord.Guild,
    user: discord.Member | discord.User,
    aprovado_por: discord.Member | discord.User,
    fdata: dict,
    respostas: list[dict],
    idx: int,
    roles_added: list[discord.Role],
    roles_removed: list[discord.Role],
) -> discord.Embed:
    total = len(respostas)
    r = respostas[idx]

    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(
        name=f"{user.name} ({user.id})",
        icon_url=user.display_avatar.url,
    )
    embed.title = "Formulario Aprovado"

    embed.add_field(
        name="Usuario",
        value=f"{user.mention}\n(`{user.id}`)",
        inline=True,
    )
    embed.add_field(
        name="Aprovado por",
        value=f"{aprovado_por.mention}\n(`{aprovado_por.id}`)",
        inline=True,
    )
    embed.add_field(
        name="Formulario",
        value=fdata.get("name", "N/A"),
        inline=True,
    )

    added_str   = " ".join(r2.mention for r2 in roles_added)   if roles_added   else "Nenhum"
    removed_str = " ".join(r2.mention for r2 in roles_removed) if roles_removed else "Nenhum"
    embed.add_field(name="Cargos Adicionados", value=added_str,   inline=True)
    embed.add_field(name="Cargos Removidos",   value=removed_str, inline=True)
    # campo vazio para alinhar grid 3x2
    embed.add_field(name="\u200b", value="\u200b", inline=True)

    embed.add_field(
        name=f"Pergunta {idx + 1}/{total}",
        value=f"**{r['pergunta']}**",
        inline=False,
    )

    if r.get("pulada"):
        resposta_val = "Pulada"
    elif not r.get("resposta"):
        resposta_val = "Sem resposta"
    else:
        resposta_val = r["resposta"]

    embed.add_field(
        name="Resposta",
        value=f"```{resposta_val}```",
        inline=False,
    )

    embed.set_footer(
        text=(
            f"{idx + 1}/{total}  \u2022  {guild.name}  \u2022  "
            f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}"
        ),
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ---------------------------------------------------------------------------
# View de REVISAO no canal de ficha (sheet_channel)
# Botoes: Anterior | Reprovar | Aprovar | Proximo
# Enviada quando o utilizador conclui o formulario — staff revisa aqui.
# ---------------------------------------------------------------------------
class FichaRevisaoView(discord.ui.View):
    def __init__(
        self,
        bot: Any,
        guild_id: int,
        user_id: int,
        fid: str,
        respostas: list[dict],
        idx: int = 0,
    ) -> None:
        super().__init__(timeout=None)
        self.bot       = bot
        self.guild_id  = guild_id
        self.user_id   = user_id
        self.fid       = fid
        self.respostas = respostas
        self.idx       = idx
        self._update_buttons()

    def _update_buttons(self) -> None:
        total = len(self.respostas)
        self.btn_anterior.disabled = (self.idx == 0)
        self.btn_proximo.disabled   = (self.idx >= total - 1)

    def _get_log_channel(self, guild: discord.Guild, fdata: dict) -> discord.TextChannel | None:
        # Canal de logs global: primeiro tenta no fdata, depois no cfg raiz
        log_channel_id = fdata.get("log_channel_id")
        if not log_channel_id:
            cfg = _cfg(self.bot, guild.id)
            log_channel_id = cfg.get("log_channel_id")
        if not log_channel_id:
            return None
        ch = guild.get_channel(log_channel_id)
        if ch and isinstance(ch, discord.TextChannel):
            return ch
        return None

    # ---- Anterior ----
    @discord.ui.button(label="Anterior", style=discord.ButtonStyle.secondary, row=0, custom_id="ficha_anterior")
    async def btn_anterior(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.idx > 0:
            self.idx -= 1
        self._update_buttons()
        guild = interaction.guild
        user  = guild.get_member(self.user_id) or await interaction.client.fetch_user(self.user_id)
        cfg   = _cfg(self.bot, guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        embed = _build_ficha_revisao_embed(guild, user, fdata, self.respostas, self.idx)
        await interaction.response.edit_message(embed=embed, view=self)

    # ---- Reprovar ----
    @discord.ui.button(label="Reprovar", style=discord.ButtonStyle.danger, row=0, custom_id="ficha_reprovar")
    async def btn_reprovar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        guild = interaction.guild
        cfg   = _cfg(self.bot, guild.id)
        fdata = cfg["forms"].get(self.fid, {})

        # Verificar permissao — apenas cargos responsaveis
        responsible_ids: list[int] = fdata.get("responsible_role_ids", [])
        if responsible_ids:
            member_role_ids = [r.id for r in interaction.user.roles]
            if not any(rid in member_role_ids for rid in responsible_ids):
                return await interaction.response.send_message(
                    "Nao tens permissao para reprovar esta ficha.", ephemeral=True
                )

        user = guild.get_member(self.user_id) or await interaction.client.fetch_user(self.user_id)

        # Desabilitar todos os botoes
        for child in self.children:
            child.disabled = True

        # Embed de reprovado na mensagem de revisao (canal de ficha)
        reprovado_embed = discord.Embed(color=0xED4245)
        reprovado_embed.set_author(
            name=f"{user.name} ({user.id})",
            icon_url=user.display_avatar.url,
        )
        reprovado_embed.title = "Formulario Reprovado"
        reprovado_embed.add_field(name="Usuario",       value=f"{user.mention} (`{user.id}`)",               inline=True)
        reprovado_embed.add_field(name="Reprovado por", value=f"{interaction.user.mention} (`{interaction.user.id}`)", inline=True)
        reprovado_embed.add_field(name="Formulario",    value=fdata.get("name", self.fid),                    inline=True)
        reprovado_embed.set_footer(
            text=f"{guild.name}  \u2022  {datetime.now(timezone.utc).strftime('%d/%m/%Y %H:%M')}",
            icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
        )
        await interaction.response.edit_message(embed=reprovado_embed, view=self)

        # Enviar log no canal de logs global
        log_ch = self._get_log_channel(guild, fdata)
        if log_ch:
            try:
                log_embed = _build_log_reprovado_embed(guild, user, interaction.user, fdata)
                await log_ch.send(embed=log_embed)
            except discord.HTTPException:
                pass

    # ---- Aprovar ----
    @discord.ui.button(label="Aprovar", style=discord.ButtonStyle.success, row=0, custom_id="ficha_aprovar")
    async def btn_aprovar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        guild = interaction.guild
        cfg   = _cfg(self.bot, guild.id)
        fdata = cfg["forms"].get(self.fid, {})

        # Verificar permissao — apenas cargos responsaveis
        responsible_ids: list[int] = fdata.get("responsible_role_ids", [])
        if responsible_ids:
            member_role_ids = [r.id for r in interaction.user.roles]
            if not any(rid in member_role_ids for rid in responsible_ids):
                return await interaction.response.send_message(
                    "Nao tens permissao para aprovar esta ficha.", ephemeral=True
                )

        target_member = guild.get_member(self.user_id)
        user          = target_member or await interaction.client.fetch_user(self.user_id)

        roles_added:   list[discord.Role] = []
        roles_removed: list[discord.Role] = []

        # Aplicar cargos se modo for "dar_cargos"
        if fdata.get("approval_mode", "dar_cargos") == "dar_cargos" and target_member:
            add_ids:    list[int] = fdata.get("approval_roles_add", [])
            remove_ids: list[int] = fdata.get("approval_roles_remove", [])

            for rid in add_ids:
                role = guild.get_role(rid)
                if role and role not in target_member.roles:
                    try:
                        await target_member.add_roles(role, reason=f"Aprovado em {fdata['name']} por {interaction.user}")
                        roles_added.append(role)
                    except discord.HTTPException:
                        pass

            for rid in remove_ids:
                role = guild.get_role(rid)
                if role and role in target_member.roles:
                    try:
                        await target_member.remove_roles(role, reason=f"Aprovado em {fdata['name']} por {interaction.user}")
                        roles_removed.append(role)
                    except discord.HTTPException:
                        pass

        # Desabilitar todos os botoes da mensagem de revisao
        for child in self.children:
            child.disabled = True

        # Atualizar a mensagem de revisao no canal de ficha com resumo de aprovacao
        aprovado_revisao_embed = discord.Embed(color=0x57F287)
        aprovado_revisao_embed.set_author(
            name=f"{user.name} ({user.id})",
            icon_url=user.display_avatar.url,
        )
        aprovado_revisao_embed.title = "Formulario Aprovado"
        aprovado_revisao_embed.add_field(name="Usuario",      value=f"{user.mention} (`{user.id}`)",               inline=True)
        aprovado_revisao_embed.add_field(name="Aprovado por", value=f"{interaction.user.mention} (`{interaction.user.id}`)", inline=True)
        aprovado_revisao_embed.add_field(name="Formulario",   value=fdata.get("name", self.fid),                    inline=True)
        added_str   = " ".join(r.mention for r in roles_added)   if roles_added   else "Nenhum"
        removed_str = " ".join(r.mention for r in roles_removed) if roles_removed else "Nenhum"
        aprovado_revisao_embed.add_field(name="Cargos Adicionados", value=added_str,   inline=True)
        aprovado_revisao_embed.add_field(name="Cargos Removidos",   value=removed_str, inline=True)
        aprovado_revisao_embed.set_footer(
            text=f"{guild.name}  \u2022  {datetime.now(timezone.utc).strftime('%d/%m/%Y %H:%M')}",
            icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
        )
        await interaction.response.edit_message(embed=aprovado_revisao_embed, view=self)

        # Enviar log de aprovacao no canal de logs global
        log_ch = self._get_log_channel(guild, fdata)
        if log_ch:
            try:
                log_embed = _build_log_aprovado_embed(
                    guild, user, interaction.user, fdata, roles_added, roles_removed
                )
                await log_ch.send(embed=log_embed)
            except discord.HTTPException:
                pass

        # Enviar ficha navegavel com todas as respostas no canal de fichas aprovadas
        # (nova mensagem separada da revisao, com FichaAprovadaView para navegacao)
        sheet_channel_id = fdata.get("sheet_channel_id")
        if sheet_channel_id:
            sheet_ch = guild.get_channel(sheet_channel_id)
            if sheet_ch and isinstance(sheet_ch, discord.TextChannel):
                ficha_view = FichaAprovadaView(
                    bot=self.bot,
                    guild_id=guild.id,
                    user_id=self.user_id,
                    aprovado_por_id=interaction.user.id,
                    fid=self.fid,
                    respostas=self.respostas,
                    roles_added_ids=[r.id for r in roles_added],
                    roles_removed_ids=[r.id for r in roles_removed],
                    idx=0,
                )
                ficha_embed = _build_ficha_aprovada_embed(
                    guild=guild,
                    user=user,
                    aprovado_por=interaction.user,
                    fdata=fdata,
                    respostas=self.respostas,
                    idx=0,
                    roles_added=roles_added,
                    roles_removed=roles_removed,
                )
                try:
                    await sheet_ch.send(embed=ficha_embed, view=ficha_view)
                except discord.HTTPException:
                    pass

    # ---- Proximo ----
    @discord.ui.button(label="Proximo", style=discord.ButtonStyle.primary, row=0, custom_id="ficha_proximo")
    async def btn_proximo(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        total = len(self.respostas)
        if self.idx < total - 1:
            self.idx += 1
        self._update_buttons()
        guild = interaction.guild
        user  = guild.get_member(self.user_id) or await interaction.client.fetch_user(self.user_id)
        cfg   = _cfg(self.bot, guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        embed = _build_ficha_revisao_embed(guild, user, fdata, self.respostas, self.idx)
        await interaction.response.edit_message(embed=embed, view=self)


# ---------------------------------------------------------------------------
# View de FICHA APROVADA — navegacao completa (enviada no sheet_channel)
# Botoes: Anterior | Proximo | Ver Respostas
# ---------------------------------------------------------------------------
class FichaAprovadaView(discord.ui.View):
    def __init__(
        self,
        bot: Any,
        guild_id: int,
        user_id: int,
        aprovado_por_id: int,
        fid: str,
        respostas: list[dict],
        roles_added_ids: list[int],
        roles_removed_ids: list[int],
        idx: int = 0,
    ) -> None:
        super().__init__(timeout=None)
        self.bot               = bot
        self.guild_id          = guild_id
        self.user_id           = user_id
        self.aprovado_por_id   = aprovado_por_id
        self.fid               = fid
        self.respostas         = respostas
        self.roles_added_ids   = roles_added_ids
        self.roles_removed_ids = roles_removed_ids
        self.idx               = idx
        self._update_buttons()

    def _update_buttons(self) -> None:
        total = len(self.respostas)
        self.btn_anterior.disabled = (self.idx == 0)
        self.btn_proximo.disabled  = (self.idx >= total - 1)

    def _get_roles(self, guild: discord.Guild) -> tuple[list[discord.Role], list[discord.Role]]:
        added   = [r for r in (guild.get_role(rid) for rid in self.roles_added_ids)   if r]
        removed = [r for r in (guild.get_role(rid) for rid in self.roles_removed_ids) if r]
        return added, removed

    @discord.ui.button(label="Anterior", style=discord.ButtonStyle.secondary, row=0, custom_id="ficha_ap_anterior")
    async def btn_anterior(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.idx > 0:
            self.idx -= 1
        self._update_buttons()
        guild         = interaction.guild
        user          = guild.get_member(self.user_id) or await interaction.client.fetch_user(self.user_id)
        aprovado_por  = guild.get_member(self.aprovado_por_id) or await interaction.client.fetch_user(self.aprovado_por_id)
        cfg           = _cfg(self.bot, guild.id)
        fdata         = cfg["forms"].get(self.fid, {})
        added, removed = self._get_roles(guild)
        embed = _build_ficha_aprovada_embed(guild, user, aprovado_por, fdata, self.respostas, self.idx, added, removed)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Proximo", style=discord.ButtonStyle.primary, row=0, custom_id="ficha_ap_proximo")
    async def btn_proximo(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        total = len(self.respostas)
        if self.idx < total - 1:
            self.idx += 1
        self._update_buttons()
        guild         = interaction.guild
        user          = guild.get_member(self.user_id) or await interaction.client.fetch_user(self.user_id)
        aprovado_por  = guild.get_member(self.aprovado_por_id) or await interaction.client.fetch_user(self.aprovado_por_id)
        cfg           = _cfg(self.bot, guild.id)
        fdata         = cfg["forms"].get(self.fid, {})
        added, removed = self._get_roles(guild)
        embed = _build_ficha_aprovada_embed(guild, user, aprovado_por, fdata, self.respostas, self.idx, added, removed)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Ver Respostas", style=discord.ButtonStyle.secondary, row=0, custom_id="ficha_ap_ver")
    async def btn_ver_respostas(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg   = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(self.fid, {})
        guild = interaction.guild
        user  = guild.get_member(self.user_id) or await interaction.client.fetch_user(self.user_id)

        embed = discord.Embed(color=0xFFFFFF, title=f"Todas as Respostas — {fdata.get('name', self.fid)}")
        embed.set_author(name=f"{user.name} ({user.id})", icon_url=user.display_avatar.url)
        for i, r in enumerate(self.respostas, 1):
            if r.get("pulada"):
                resposta_val = "Pulada"
            elif not r.get("resposta"):
                resposta_val = "Sem resposta"
            else:
                resposta_val = r["resposta"]
            embed.add_field(
                name=f"{i}. {r['pergunta'][:200]}",
                value=resposta_val[:1024],
                inline=False,
            )
        embed.set_footer(
            text=f"{datetime.now(timezone.utc).strftime('%d/%m/%Y %H:%M')}",
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


# ---------------------------------------------------------------------------
# View publica do painel — persistente
# ---------------------------------------------------------------------------
class PainelPublicoView(discord.ui.View):
    def __init__(self, bot: Any, fid: str) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.fid = fid
        btn = discord.ui.Button(
            label="Abrir Formulario",
            style=discord.ButtonStyle.primary,
            custom_id=f"formulario_abrir_{fid}",
            row=0,
        )
        btn.callback = self._callback
        self.add_item(btn)

    async def _callback(self, interaction: discord.Interaction) -> None:
        await _iniciar_formulario(interaction, self.bot, self.fid)


# ---------------------------------------------------------------------------
# Fluxo principal de preenchimento do formulario
# ---------------------------------------------------------------------------
async def _iniciar_formulario(interaction: discord.Interaction, bot: Any, fid: str) -> None:
    guild = interaction.guild
    user  = interaction.user

    cfg   = _cfg(bot, guild.id)
    fdata = cfg["forms"].get(fid)
    if not fdata:
        return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)

    if fdata.get("limit_one_submission", False):
        submissions: list[int] = fdata.setdefault("submissions", [])
        if user.id in submissions:
            return await interaction.response.send_message(
                "Ja submeteste uma resposta para este formulario.", ephemeral=True
            )

    lock = _get_user_lock(user.id)
    if lock.locked():
        return await interaction.response.send_message(
            "Ja tens um formulario em andamento. Conclui-o antes de iniciar outro.", ephemeral=True
        )

    questions: list[dict] = fdata.get("questions", [])
    if not questions:
        return await interaction.response.send_message(
            "Este formulario nao tem perguntas configuradas.", ephemeral=True
        )

    category_id = fdata.get("category_id")
    category    = guild.get_channel(category_id) if category_id else None
    if not isinstance(category, discord.CategoryChannel):
        return await interaction.response.send_message(
            "Categoria do formulario nao configurada ou invalida.", ephemeral=True
        )

    await interaction.response.defer(ephemeral=True)

    async with lock:
        overwrites: dict[Any, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            ),
        }
        for rid in fdata.get("responsible_role_ids", []):
            role = guild.get_role(rid)
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=False,
                    read_message_history=True,
                )

        nome_canal = f"form-{user.name[:20].lower().replace(' ', '-')}"
        try:
            canal: discord.TextChannel = await guild.create_text_channel(
                name=nome_canal,
                category=category,
                overwrites=overwrites,
                reason=f"Formulario {fdata['name']} — {user}",
            )
        except discord.HTTPException as e:
            return await interaction.followup.send(
                f"Nao foi possivel criar o canal: {e}", ephemeral=True
            )

        await interaction.followup.send(
            f"Canal criado: {canal.mention} — responde as perguntas la.", ephemeral=True
        )

        total_q = len(questions)
        boas_vindas = discord.Embed(color=0xFFFFFF)
        boas_vindas.set_author(
            name=guild.name,
            icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
        )
        boas_vindas.title = fdata["name"]
        boas_vindas.description = (
            f"{user.mention}, bem-vindo ao teu formulario!\n\n"
            f"Tens **{total_q} pergunta(s)** para responder.\n"
            "Responde directamente no chat.\n"
            "Para perguntas opcionais podes escrever **pular** para ignorar.\n"
            "Escreve **cancelar** a qualquer momento para abandonar."
        )
        boas_vindas.set_footer(
            text=f"{guild.name}  \u2022  Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}",
            icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
        )
        await canal.send(embed=boas_vindas)

        respostas: list[dict] = []
        cancelado = False

        def check_msg(m: discord.Message) -> bool:
            return m.author.id == user.id and m.channel.id == canal.id

        def montar_embed_pergunta(idx: int) -> discord.Embed:
            q = questions[idx]
            texto_q = q["text"]
            required = q.get("required", True)
            timeout = q.get("timeout", 300)
            num = idx + 1

            pergunta_embed = discord.Embed(color=0xFFFFFF)
            pergunta_embed.set_author(
                name=f"{user.name} — preenchendo formulario",
                icon_url=user.display_avatar.url,
            )
            pergunta_embed.title = f"Pergunta {num} de {total_q}"
            pergunta_embed.description = f"```{texto_q}```"

            if not required:
                pergunta_embed.add_field(
                    name="Opcional",
                    value="Podes escrever **pular** para saltar esta pergunta.",
                    inline=False,
                )

            progresso_str = f"Progresso  {num - 1}/{total_q}"
            pergunta_embed.add_field(
                name=progresso_str,
                value=f"Expira em {timeout} segundos.",
                inline=False,
            )
            pergunta_embed.set_footer(
                text=f"{guild.name}  \u2022  Digite 'cancelar' para sair",
                icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
            )
            return pergunta_embed

        async def editar_painel(embed: discord.Embed) -> None:
            try:
                await painel_msg.edit(embed=embed)
            except discord.HTTPException:
                pass

        painel_msg = await canal.send(embed=montar_embed_pergunta(0))

        for idx, q in enumerate(questions):
            texto_q = q["text"]
            required = q.get("required", True)
            timeout = q.get("timeout", 300)

            try:
                msg = await bot.wait_for("message", check=check_msg, timeout=timeout)
            except asyncio.TimeoutError:
                timeout_embed = discord.Embed(color=0xFF0000)
                timeout_embed.description = (
                    f"{user.mention}, o tempo para responder esgotou.\n"
                    "O formulario foi cancelado automaticamente."
                )
                await editar_painel(timeout_embed)
                cancelado = True
                break

            resposta = msg.content.strip()

            try:
                await msg.delete()
            except discord.HTTPException:
                pass

            if resposta.lower() == "cancelar":
                cancel_embed = discord.Embed(color=0xFF0000)
                cancel_embed.description = f"{user.mention}, formulario cancelado."
                await editar_painel(cancel_embed)
                cancelado = True
                break

            if not required and resposta.lower() == "pular":
                respostas.append({"pergunta": texto_q, "resposta": None, "pulada": True})
            else:
                respostas.append({"pergunta": texto_q, "resposta": resposta, "pulada": False})

            prox_idx = idx + 1
            if prox_idx < total_q:
                await editar_painel(montar_embed_pergunta(prox_idx))

        if cancelado:
            await asyncio.sleep(5)
            try:
                await canal.delete(reason="Formulario cancelado/timeout")
            except discord.HTTPException:
                pass
            return

        if fdata.get("limit_one_submission", False):
            fdata.setdefault("submissions", []).append(user.id)
            _save(bot)

        concluido_embed = discord.Embed(color=0x57F287)
        concluido_embed.set_author(
            name=guild.name,
            icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
        )
        concluido_embed.title = "Formulario concluido!"
        concluido_embed.description = (
            f"{user.mention}, as tuas respostas foram enviadas com sucesso.\n"
            "Este canal sera removido em breve."
        )
        concluido_embed.set_footer(
            text=f"Hoje as {datetime.now(timezone.utc).strftime('%H:%M')}",
            icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
        )
        await editar_painel(concluido_embed)

        # -----------------------------------------------------------------------
        # Enviar ficha de REVISAO no canal de FICHA (sheet_channel_id)
        # O staff revisa aqui com os botoes Anterior / Reprovar / Aprovar / Proximo
        # O canal de logs so recebe o resumo APOS a decisao do staff
        # -----------------------------------------------------------------------
        sheet_channel_id = fdata.get("sheet_channel_id")
        if sheet_channel_id:
            sheet_ch = guild.get_channel(sheet_channel_id)
            if sheet_ch and isinstance(sheet_ch, discord.TextChannel):
                revisao_embed = _build_ficha_revisao_embed(guild, user, fdata, respostas, 0)
                revisao_view  = FichaRevisaoView(
                    bot=bot,
                    guild_id=guild.id,
                    user_id=user.id,
                    fid=fid,
                    respostas=respostas,
                    idx=0,
                )
                try:
                    msg_sheet = await sheet_ch.send(embed=revisao_embed, view=revisao_view)
                    bot.add_view(revisao_view, message_id=msg_sheet.id)
                except discord.HTTPException:
                    pass

        await asyncio.sleep(5)
        try:
            await canal.delete(reason=f"Formulario {fdata['name']} concluido por {user}")
        except discord.HTTPException:
            pass


# ---------------------------------------------------------------------------
# View — Detalhe do formulario
# ---------------------------------------------------------------------------
class FormDetailView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, fid: str) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.fid = fid

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=0)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        forms = cfg.get("forms", {})
        embed = _build_gerenciar_embed(interaction.guild, forms)
        view = GerenciarView(self.bot, self.owner_id, interaction.guild, forms)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Configurar Canais", style=discord.ButtonStyle.primary, row=0)
    async def btn_canais(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid, {})
        embed = _build_configurar_canais_embed(interaction.guild, fdata)
        view = ConfigurarCanaisView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Cargos Responsaveis", style=discord.ButtonStyle.primary, row=0)
    async def btn_cargos(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid, {})
        embed = _build_cargos_responsaveis_embed(interaction.guild, fdata)
        view = CargosResponsaveisView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Configurar Botao", style=discord.ButtonStyle.primary, row=0)
    async def btn_botao(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid, {})
        embed = _build_configurar_botao_embed(interaction.guild, fdata)
        view = ConfigurarBotaoView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Perguntas", style=discord.ButtonStyle.primary, row=0)
    async def btn_perguntas(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid, {})
        embed = _build_perguntas_embed(interaction.guild, fdata)
        view = PerguntasView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Categoria", style=discord.ButtonStyle.primary, row=1)
    async def btn_categoria(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid, {})
        embed = _build_categoria_embed(interaction.guild, fdata)
        view = CategoriaView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Aprovacao", style=discord.ButtonStyle.primary, row=1)
    async def btn_aprovacao(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        embed = _build_aprovacao_embed(interaction.guild, fdata)
        view = AprovacaoView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Limitar Envio", style=discord.ButtonStyle.primary, row=1)
    async def btn_limitar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        current = fdata.get("limit_one_submission", False)
        fdata["limit_one_submission"] = not current
        _save(self.bot)
        novo = fdata["limit_one_submission"]
        feedback_embed = discord.Embed(color=0x57F287 if novo else 0x99AAB5)
        feedback_embed.description = f"{interaction.user.mention} limite de envio **{'ativado' if novo else 'desativado'}**."
        await interaction.response.send_message(embed=feedback_embed, ephemeral=True)
        updated_fdata = cfg.get("forms", {}).get(self.fid, {})
        detail_embed = _build_form_detail_embed(interaction.guild, self.fid, updated_fdata)
        await interaction.followup.send(embed=detail_embed, ephemeral=True)

    @discord.ui.button(label="Embeds", style=discord.ButtonStyle.primary, row=1)
    async def btn_embeds(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg.get("forms", {}).get(self.fid)
        if not fdata:
            return await interaction.followup.send("Formulario nao encontrado.", ephemeral=True)
        embed = _build_embeds_embed(interaction.guild, fdata)
        view = EmbedsView(self.bot, self.owner_id, interaction.guild, self.fid)
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)

    @discord.ui.button(label="Deletar Formulario", style=discord.ButtonStyle.danger, row=1)
    async def btn_deletar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        forms: dict = cfg.get("forms", {})
        fdata = forms.pop(self.fid, None)
        if fdata:
            _save(self.bot)
            nome = fdata.get("name", self.fid)
            remaining = len(forms)
            slots = MAX_FORMS - remaining
            await interaction.response.edit_message(
                content=(
                    f"Formulario **{nome}** eliminado.\n"
                    f"Formularios: {remaining}/{MAX_FORMS}  \u2014  {slots} slot(s) restante(s)."
                ),
                embed=None, view=None,
            )
        else:
            await interaction.response.edit_message(content="Formulario nao encontrado.", embed=None, view=None)
        embed = _build_gerenciar_embed(interaction.guild, forms)
        view = GerenciarView(self.bot, self.owner_id, interaction.guild, forms)
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# Dropdown de seleccao de formulario
# ---------------------------------------------------------------------------
class FormSelect(discord.ui.Select):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, forms: dict) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        options = [
            discord.SelectOption(label=fdata["name"], value=fid, description=f"ID: {fid}")
            for fid, fdata in forms.items()
        ]
        super().__init__(placeholder="Selecione o formulario para gerenciar", min_values=1, max_values=1, options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("Sem permissao.", ephemeral=True)
        fid = self.values[0]
        cfg = _cfg(self.bot, interaction.guild.id)
        fdata = cfg["forms"].get(fid)
        if not fdata:
            return await interaction.response.send_message("Formulario nao encontrado.", ephemeral=True)
        embed = _build_form_detail_embed(interaction.guild, fid, fdata)
        view = FormDetailView(self.bot, self.owner_id, interaction.guild, fid)
        await interaction.response.edit_message(embed=embed, view=view)


class GerenciarView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, forms: dict) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        if forms:
            self.add_item(FormSelect(bot, owner_id, guild, forms))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed = _build_main_embed(interaction.guild)
        view = MainView(self.bot, self.owner_id, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=view)


class MainView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Inicio", style=discord.ButtonStyle.secondary, row=0)
    async def btn_inicio(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed = _build_main_embed(interaction.guild)
        view = MainView(self.bot, self.owner_id, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=0)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        embed, view = await build_panel(interaction.guild, self.bot, cfg, owner_id=self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Gerenciar Formularios", style=discord.ButtonStyle.primary, row=1)
    async def btn_gerenciar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        forms: dict = cfg.get("forms", {})
        if not forms:
            return await interaction.response.send_message(
                "Nao ha formularios criados ainda. Usa 'Criar Formulario' primeiro.", ephemeral=True,
            )
        embed = _build_gerenciar_embed(interaction.guild, forms)
        view = GerenciarView(self.bot, self.owner_id, interaction.guild, forms)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Criar Formulario", style=discord.ButtonStyle.primary, row=1)
    async def btn_criar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        forms: dict = cfg.get("forms", {})
        if len(forms) >= MAX_FORMS:
            return await interaction.response.send_message(
                f"Limite de {MAX_FORMS} formularios atingido. Remove um antes de criar outro.", ephemeral=True,
            )

        await interaction.response.send_message(
            "Em que canal queres criar o formulario?\nMenciona o canal ou envia o ID no chat.", ephemeral=True,
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await self.bot.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            return await interaction.followup.send("Tempo esgotado.", ephemeral=True)

        channel = _parse_channel(interaction.guild, msg.content)
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        if channel is None:
            return await interaction.followup.send(
                "Canal nao encontrado. Usa uma mencao valida ou um ID correcto.", ephemeral=True,
            )

        await interaction.followup.send(
            f"Canal definido: {channel.mention}\nAgora envia o nome do formulario.", ephemeral=True,
        )

        try:
            msg2 = await self.bot.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            return await interaction.followup.send("Tempo esgotado.", ephemeral=True)

        form_name = msg2.content.strip()[:64]
        try:
            await msg2.delete()
        except discord.HTTPException:
            pass

        if not form_name:
            return await interaction.followup.send("Nome invalido. Operacao cancelada.", ephemeral=True)

        fid = _next_form_id(forms)
        cfg["forms"][fid] = {
            "name": form_name,
            "channel_id": channel.id,
            "panel_channel_id": None,
            "sheet_channel_id": None,
            "log_channel_id": None,
            "responsible_role_ids": [],
            "questions": [],
            "button_label": "Abrir Formulario",
            "button_emoji": None,
            "button_color": _BUTTON_COLORS_DEFAULT,
            "category_id": None,
            "approval_roles": [],
            "approval_roles_add": [],
            "approval_roles_remove": [],
            "approval_mode": "dar_cargos",
            "limit_one_submission": False,
            "embed_painel": None,
            "submissions": [],
        }
        _save(self.bot)

        total = len(cfg["forms"])
        slots = MAX_FORMS - total
        await interaction.followup.send(
            f"Formulario **{form_name}** criado com sucesso em {channel.mention}.\n"
            f"Formularios: {total}/{MAX_FORMS}  \u2014  {slots} slot(s) restante(s).",
            ephemeral=True,
        )


# ---------------------------------------------------------------------------
# Panel builder
# ---------------------------------------------------------------------------
async def build_panel(guild: discord.Guild, bot: Any, config: Any, owner_id: int | None = None):
    embed = _build_main_embed(guild)
    view = MainView(bot, owner_id, guild)
    return embed, view


class ConfigView(SectionConfigView):
    def __init__(self, bot: Any, owner_id: int, module_slug: str) -> None:
        super().__init__(bot, owner_id, module_slug, section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS)


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------
class FormularioListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        for guild in self.bot.guilds:
            try:
                cfg = _cfg(self.bot, guild.id)
                for fid in cfg.get("forms", {}).keys():
                    view = PainelPublicoView(self.bot, fid)
                    self.bot.add_view(view)
            except Exception:
                pass

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = interaction.data.get("custom_id", "")
        if not custom_id.startswith("formulario_abrir_"):
            return
        fid = custom_id[len("formulario_abrir_"):]
        await _iniciar_formulario(interaction, self.bot, fid)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        if message.content.startswith("!formulario"):
            embed = discord.Embed(title="Formulario de Staff", description="Use o painel para responder.")
            await message.reply(embed=embed)


async def setup(bot: Any) -> None:
    await bot.add_cog(FormularioListener(bot))