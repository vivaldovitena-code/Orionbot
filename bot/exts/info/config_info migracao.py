from __future__ import annotations

import datetime as _dt

import discord
from discord import ui

# ---------------------------------------------------------------------------
# Metadados do módulo
# ---------------------------------------------------------------------------

MENU_INFO = {"name": "Migração e Recrutamento", "description": "Configure o sistema de Migração e Recrutamentos"}
SECTION = "Migração e Recrutamento"
TITLE = "Migração e recrutamento"
DESCRIPTION = "Configure o sistema de Migração e Recrutamentos"

DEFAULTS = {
    "enabled": True,
    "cache_seconds": 300,
    "restricted_role_ids": [],
    "migs_feitas": 0,
    "recs_feitos": 0,
    "pontos_por_mig": 0,
    "pontos_por_rec": 0,
    "observacoes": "Agora é possível configurar cada área em específico.",
}

# Defaults específicos do sub-painel "Configurando Migração"
MIG_DEFAULTS = {
    "cargos_autorizados": [],
    "cargos_migracao": [],
    "pontos_mig": 0,
    "canal_fichas_id": None,
    "canal_logs_id": None,
    "modo": None,
    "topico_id": None,
    "categoria_id": None,
    "perguntas": ["Pessoas", "Url do Servidor"],
}

MIG_OBSERVACOES = (
    "Se você definir uma categoria, o topico será removido e os tickets "
    "serão por canais. Se você definir um topico, a categoria será "
    "removida e os tickets serão por topicos."
)

# Defaults específicos do sub-painel "Configurando Recrutamento"
REC_DEFAULTS = {
    "cargos_autorizados": [],
    "cargos_recrutamento": [],
    "pontos_rec": 0,
    "canal_fichas_id": None,
    "canal_logs_id": None,
    "modo": None,
    "topico_id": None,
    "categoria_id": None,
    "perguntas": ["Nome", "Experiência"],
}

REC_OBSERVACOES = (
    "Se você definir uma categoria, o topico será removido e os tickets "
    "serão por canais. Se você definir um topico, a categoria será "
    "removida e os tickets serão por topicos."
)

COR_PAINEL = discord.Color.from_str("#2b2640")

# Defaults do embed interno (o que é enviado dentro do ticket de migração)
EMBED_INTERNA_DEFAULTS: dict = {
    "titulo": None,
    "descricao": None,
    "imagem_url": None,
    "imagem_canto_url": None,
}

# Defaults do "Embed Painel" — o painel público enviado com o dropdown
# Migração/Recrutamento. Estrutura idêntica à da embed interna.
EMBED_PAINEL_DEFAULTS: dict = {
    "titulo": None,
    "descricao": None,
    "imagem_url": None,
    "imagem_canto_url": None,
}

EMBED_INTERNA_AVISO = (
    "Todos os campos os quais estiverem vazios não irão aparecer ao enviar a mensagem."
)

# ---------------------------------------------------------------------------
# Constantes do fluxo de Fichas / Tickets (Painel Público)
# ---------------------------------------------------------------------------

MAX_PERGUNTAS = 5  # limite de discord.ui.Modal (5 TextInputs)

# Áreas suportadas pelo painel público — usadas para resolver config/seção
AREA_MIGRACAO = "migracao"
AREA_RECRUTAMENTO = "recrutamento"

AREA_INFO = {
    AREA_MIGRACAO: {
        "secao": "Migração",
        "defaults": None,  # preenchido logo abaixo (MIG_DEFAULTS) para evitar ciclo de definição
        "rotulo": "Migração",
        "acao": "migração",
        "contador_key": "migs_feitas",
        "pontos_key": "pontos_mig",
        "cargos_key": "cargos_migracao",
        # Nome do evento disparado via bot.dispatch ao finalizar o ticket
        "evento_concluido": "staff_migracao_concluido",
    },
    AREA_RECRUTAMENTO: {
        "secao": "Recrutamento",
        "defaults": None,
        "rotulo": "Recrutamento",
        "acao": "recrutamento",
        "contador_key": "recs_feitos",
        "pontos_key": "pontos_rec",
        "cargos_key": "cargos_recrutamento",
        # Nome do evento disparado via bot.dispatch ao finalizar o ticket
        "evento_concluido": "staff_recrutamento_concluido",
    },
}

# Estado em memória dos tickets ativos: ticket_channel_id -> dados do atendimento
TICKETS_ATIVOS: dict[int, dict] = {}

# Estado em memória das fichas pendentes: ficha_message_id -> dados da ficha
FICHAS_PENDENTES: dict[int, dict] = {}


# ---------------------------------------------------------------------------
# Helpers de config
# ---------------------------------------------------------------------------

def _get_section_config(config: dict, section: str, defaults: dict) -> dict:
    data = dict(defaults)
    data.update((config or {}).get(section, {}))
    return data


def _set_section_config(config: dict, section: str, data: dict) -> None:
    config.setdefault(section, {})
    config[section].update(data)


def _fmt_roles(role_ids: list[int], guild: discord.Guild | None) -> str:
    if not role_ids:
        return "N/A"
    if guild is None:
        return ", ".join(f"<@&{rid}>" for rid in role_ids)
    mentions = []
    for rid in role_ids:
        role = guild.get_role(rid)
        mentions.append(role.mention if role else f"<@&{rid}>")
    return ", ".join(mentions) if mentions else "N/A"


def _fmt_channel(channel_id: int | None) -> str:
    return f"<#{channel_id}>" if channel_id else "N/A"


def _aviso_embed(texto: str) -> discord.Embed:
    return discord.Embed(description=texto, color=discord.Color.from_str("#ffffff"))


def _dropdown_embed(texto: str) -> discord.Embed:
    return discord.Embed(description=texto, color=discord.Color.from_str("#ffffff"))


# ---------------------------------------------------------------------------
# Construção do embed principal (overview do módulo)
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot: discord.Client, config: dict) -> discord.Embed:
    data = _get_section_config(config, SECTION, DEFAULTS)

    embed = discord.Embed(
        title=f"{TITLE} - {guild.me.display_name if guild else bot.user.name}",
        color=COR_PAINEL,
    )

    bot_avatar = bot.user.display_avatar.url if bot.user else None
    embed.set_author(
        name=TITLE,
        icon_url=bot_avatar,
    )

    if guild and guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    embed.add_field(
        name="Informações",
        value=(
            f"Migs feitas: `{data['migs_feitas']} migs`\n"
            f"Recs feitos: `{data['recs_feitos']} recs`\n"
            f"Pontos por mig: `{data['pontos_por_mig']} pontos`\n"
            f"Pontos por rec: `{data['pontos_por_rec']} pontos`"
        ),
        inline=False,
    )

    embed.add_field(
        name="Observações",
        value=data["observacoes"],
        inline=False,
    )

    footer_icon = bot.user.display_avatar.url if bot.user else None
    embed.set_footer(text=guild.name if guild else "", icon_url=footer_icon)
    embed.timestamp = _dt.datetime.now()

    return embed


# ---------------------------------------------------------------------------
# Sub-painel: "Configurando Migração"
# ---------------------------------------------------------------------------

def _build_mig_embed(guild: discord.Guild, bot: discord.Client, mig_data: dict) -> discord.Embed:
    embed = discord.Embed(
        title="Configurando Migração",
        color=COR_PAINEL,
    )

    bot_avatar = bot.user.display_avatar.url if bot.user else None
    embed.set_author(name="Configurando Migração", icon_url=bot_avatar)

    if guild and guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    embed.add_field(
        name="Informações",
        value=(
            f"Cargos autorizados: {_fmt_roles(mig_data['cargos_autorizados'], guild)}\n"
            f"Cargos Migração: {_fmt_roles(mig_data['cargos_migracao'], guild)}\n"
            f"Pontos: `{mig_data['pontos_mig']}`"
        ),
        inline=False,
    )

    embed.add_field(
        name="Canais",
        value=(
            f"Fichas: {_fmt_channel(mig_data['canal_fichas_id'])}\n"
            f"Logs: {_fmt_channel(mig_data['canal_logs_id'])}\n"
            f"Categoria: {_fmt_channel(mig_data['categoria_id'])}\n"
            f"Topico: {_fmt_channel(mig_data['topico_id'])}"
        ),
        inline=False,
    )

    embed.add_field(name="Observações", value=MIG_OBSERVACOES, inline=False)

    footer_icon = bot.user.display_avatar.url if bot.user else None
    embed.set_footer(text=guild.name if guild else "", icon_url=footer_icon)
    embed.timestamp = _dt.datetime.now()
    return embed


# ---------------------------------------------------------------------------
# Sub-painel: "Configurando Recrutamento"
# ---------------------------------------------------------------------------

def _build_rec_embed(guild: discord.Guild, bot: discord.Client, rec_data: dict) -> discord.Embed:
    embed = discord.Embed(
        title="Configurando Recrutamento",
        color=COR_PAINEL,
    )

    bot_avatar = bot.user.display_avatar.url if bot.user else None
    embed.set_author(name="Configurando Recrutamento", icon_url=bot_avatar)

    if guild and guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    embed.add_field(
        name="Informações",
        value=(
            f"Cargos autorizados: {_fmt_roles(rec_data['cargos_autorizados'], guild)}\n"
            f"Cargos Recrutamento: {_fmt_roles(rec_data['cargos_recrutamento'], guild)}\n"
            f"Pontos: `{rec_data['pontos_rec']}`"
        ),
        inline=False,
    )

    embed.add_field(
        name="Canais",
        value=(
            f"Fichas: {_fmt_channel(rec_data['canal_fichas_id'])}\n"
            f"Logs: {_fmt_channel(rec_data['canal_logs_id'])}\n"
            f"Categoria: {_fmt_channel(rec_data['categoria_id'])}\n"
            f"Topico: {_fmt_channel(rec_data['topico_id'])}"
        ),
        inline=False,
    )

    embed.add_field(name="Observações", value=REC_OBSERVACOES, inline=False)

    footer_icon = bot.user.display_avatar.url if bot.user else None
    embed.set_footer(text=guild.name if guild else "", icon_url=footer_icon)
    embed.timestamp = _dt.datetime.now()
    return embed


# ---------------------------------------------------------------------------
# Embed Interna — preview em tempo real
# ---------------------------------------------------------------------------

def _build_embed_interna_preview(
    bot: discord.Client,
    ei_data: dict,
    guild: discord.Guild | None = None,
) -> discord.Embed:
    titulo = ei_data.get("titulo") or None
    descricao = ei_data.get("descricao") or None

    embed = discord.Embed(
        title=titulo or discord.utils.MISSING,
        description=descricao or discord.utils.MISSING,
        color=COR_PAINEL,
    )

    if titulo:
        embed.title = titulo
    else:
        embed.title = None  # type: ignore[assignment]

    if descricao:
        embed.description = descricao
    else:
        embed.description = None  # type: ignore[assignment]

    imagem_url = ei_data.get("imagem_url") or None
    if imagem_url:
        embed.set_image(url=imagem_url)

    imagem_canto_url = ei_data.get("imagem_canto_url") or None
    if imagem_canto_url:
        embed.set_thumbnail(url=imagem_canto_url)

    if not any([titulo, descricao, imagem_url, imagem_canto_url]):
        embed.add_field(
            name="Observações",
            value=EMBED_INTERNA_AVISO,
            inline=False,
        )

    bot_avatar = bot.user.display_avatar.url if bot.user else None
    embed.set_footer(text=guild.name if guild else "", icon_url=bot_avatar)
    embed.timestamp = _dt.datetime.now()

    return embed


def _build_embed_painel_preview(
    bot: discord.Client,
    ep_data: dict,
    guild: discord.Guild | None = None,
) -> discord.Embed:
    titulo = ep_data.get("titulo") or None
    descricao = ep_data.get("descricao") or None

    embed = discord.Embed(color=COR_PAINEL)

    embed.title = titulo if titulo else None  # type: ignore[assignment]
    embed.description = descricao if descricao else None  # type: ignore[assignment]

    imagem_url = ep_data.get("imagem_url") or None
    if imagem_url:
        embed.set_image(url=imagem_url)

    imagem_canto_url = ep_data.get("imagem_canto_url") or None
    if imagem_canto_url:
        embed.set_thumbnail(url=imagem_canto_url)

    if not any([titulo, descricao, imagem_url, imagem_canto_url]):
        embed.add_field(
            name="Observações",
            value=EMBED_INTERNA_AVISO,
            inline=False,
        )

    bot_avatar = bot.user.display_avatar.url if bot.user else None
    embed.set_footer(text=guild.name if guild else "", icon_url=bot_avatar)
    embed.timestamp = _dt.datetime.now()

    return embed


# ---------------------------------------------------------------------------
# Embed Interna — helpers de coleta via chat
# ---------------------------------------------------------------------------

async def _ask_ei_texto_via_chat(
    interaction: discord.Interaction,
    bot: discord.Client,
    *,
    campo: str,
) -> str | None:
    embed = discord.Embed(
        description=f"Envie no chat o {campo.lower()} desejado\nDigite `cancelar` para cancelar a opção",
        color=discord.Color.from_str("#ffffff"),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)

    def check(msg: discord.Message) -> bool:
        return (
            msg.author.id == interaction.user.id
            and msg.channel.id == interaction.channel.id
        )

    try:
        resposta = await bot.wait_for("message", check=check, timeout=120)
    except TimeoutError:
        await interaction.followup.send(embed=_aviso_embed(f"Tempo esgotado. Clique em **Definir {campo}** novamente para tentar de novo."),
            ephemeral=True)
        return None

    conteudo = resposta.content.strip()

    try:
        await resposta.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass

    if conteudo.lower() == "cancelar":
        return None

    return conteudo


async def _ask_ei_url_via_chat(
    interaction: discord.Interaction,
    bot: discord.Client,
    *,
    campo: str,
) -> tuple[str, bytes, str] | None:
    embed = discord.Embed(
        description=(
            f"Envie no chat a {campo.lower()} desejada\n"
            "Você pode enviar a imagem diretamente ou colar um link\n"
            "Digite `!remover` para remover a imagem atual\n"
            "Digite `cancelar` para cancelar a opção"
        ),
        color=discord.Color.from_str("#ffffff"),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)

    def check(msg: discord.Message) -> bool:
        return (
            msg.author.id == interaction.user.id
            and msg.channel.id == interaction.channel.id
        )

    try:
        resposta = await bot.wait_for("message", check=check, timeout=120)
    except TimeoutError:
        await interaction.followup.send(embed=_aviso_embed(f"Tempo esgotado. Clique em **Definir {campo}** novamente para tentar de novo."),
            ephemeral=True)
        return None

    conteudo = resposta.content.strip()

    if resposta.attachments:
        anexo = resposta.attachments[0]
        if not (anexo.content_type and anexo.content_type.startswith("image/")):
            try:
                await resposta.delete()
            except (discord.Forbidden, discord.NotFound, discord.HTTPException):
                pass
            await interaction.followup.send(embed=_aviso_embed(f"O arquivo enviado não é uma imagem válida. Clique em **Definir {campo}** novamente."),
                ephemeral=True)
            return None

        try:
            dados = await anexo.read()
        except Exception:
            dados = b""

        try:
            await resposta.delete()
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass

        return ("__bytes__", dados, anexo.filename)

    try:
        await resposta.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass

    if conteudo.lower() == "cancelar":
        return None

    if conteudo.lower() == "!remover":
        return ("__remover__", b"", "")

    if not conteudo.startswith(("http://", "https://")):
        await interaction.followup.send(embed=_aviso_embed("URL inválida. Precisa começar com `http://` ou `https://`. "
            f"Clique em **Definir {campo}** novamente."),
            ephemeral=True)
        return None

    return (conteudo, b"", "")


# ---------------------------------------------------------------------------
# EmbedInternaView — editor visual com entrada via chat (Migração)
# ---------------------------------------------------------------------------

class EmbedInternaView(ui.View):
    def __init__(
        self,
        bot: discord.Client,
        owner_id: int,
        mig_config: dict,
        parent_view: "MigConfigView",
    ) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.mig_config = mig_config
        self.parent_view = parent_view
        self.ei_data: dict = _get_section_config(
            mig_config, "embed_interna", EMBED_INTERNA_DEFAULTS
        )
        self._bytes_imagem: bytes = b""
        self._filename_imagem: str = ""
        self._bytes_canto: bytes = b""
        self._filename_canto: str = ""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_aviso_embed("Apenas quem abriu este painel pode interagir."), ephemeral=True)
            return False
        return True

    def persist(self) -> None:
        _set_section_config(self.mig_config, "embed_interna", self.ei_data)

    def _montar_attachments(self) -> list[discord.File]:
        arquivos: list[discord.File] = []
        if self._bytes_imagem:
            arquivos.append(
                discord.File(
                    fp=__import__("io").BytesIO(self._bytes_imagem),
                    filename=self._filename_imagem,
                )
            )
        if self._bytes_canto:
            arquivos.append(
                discord.File(
                    fp=__import__("io").BytesIO(self._bytes_canto),
                    filename=self._filename_canto,
                )
            )
        return arquivos

    async def _atualizar_painel(self, interaction: discord.Interaction) -> None:
        embed = _build_embed_interna_preview(self.bot, self.ei_data, interaction.guild)
        arquivos = self._montar_attachments()
        try:
            await interaction.message.edit(embed=embed, view=self, attachments=arquivos)
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass

    @ui.button(label="Definir Título", style=discord.ButtonStyle.primary, row=0)
    async def btn_titulo(self, interaction: discord.Interaction, button: ui.Button) -> None:
        valor = await _ask_ei_texto_via_chat(interaction, self.bot, campo="Título")
        if valor is None:
            return
        self.ei_data["titulo"] = valor or None
        self.persist()
        await self._atualizar_painel(interaction)

    @ui.button(label="Definir Descrição", style=discord.ButtonStyle.primary, row=0)
    async def btn_descricao(self, interaction: discord.Interaction, button: ui.Button) -> None:
        valor = await _ask_ei_texto_via_chat(interaction, self.bot, campo="Descrição")
        if valor is None:
            return
        self.ei_data["descricao"] = valor or None
        self.persist()
        await self._atualizar_painel(interaction)

    @ui.button(label="Definir Imagem", style=discord.ButtonStyle.primary, row=0)
    async def btn_imagem(self, interaction: discord.Interaction, button: ui.Button) -> None:
        resultado = await _ask_ei_url_via_chat(interaction, self.bot, campo="Imagem")
        if resultado is None:
            return

        tipo, dados, filename = resultado

        if tipo == "__remover__":
            self.ei_data["imagem_url"] = None
            self._bytes_imagem = b""
            self._filename_imagem = ""
        elif tipo == "__bytes__":
            self._bytes_imagem = dados
            self._filename_imagem = filename
            self.ei_data["imagem_url"] = f"attachment://{filename}"
        else:
            self._bytes_imagem = b""
            self._filename_imagem = ""
            self.ei_data["imagem_url"] = tipo or None

        self.persist()
        await self._atualizar_painel(interaction)

    @ui.button(label="Definir Imagem de Canto", style=discord.ButtonStyle.primary, row=0)
    async def btn_imagem_canto(self, interaction: discord.Interaction, button: ui.Button) -> None:
        resultado = await _ask_ei_url_via_chat(interaction, self.bot, campo="Imagem de Canto")
        if resultado is None:
            return

        tipo, dados, filename = resultado

        if tipo == "__remover__":
            self.ei_data["imagem_canto_url"] = None
            self._bytes_canto = b""
            self._filename_canto = ""
        elif tipo == "__bytes__":
            self._bytes_canto = dados
            self._filename_canto = filename
            self.ei_data["imagem_canto_url"] = f"attachment://{filename}"
        else:
            self._bytes_canto = b""
            self._filename_canto = ""
            self.ei_data["imagem_canto_url"] = tipo or None

        self.persist()
        await self._atualizar_painel(interaction)

    @ui.button(label="Resetar Embed", style=discord.ButtonStyle.danger, row=1)
    async def btn_resetar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        self.ei_data = dict(EMBED_INTERNA_DEFAULTS)
        self._bytes_imagem = b""
        self._filename_imagem = ""
        self._bytes_canto = b""
        self._filename_canto = ""
        self.persist()
        embed = _build_embed_interna_preview(self.bot, self.ei_data, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self, attachments=[])

    @ui.button(label="Voltar", style=discord.ButtonStyle.success, row=1)
    async def btn_voltar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        embed = self.parent_view.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.parent_view, attachments=[])


# ---------------------------------------------------------------------------
# EmbedInternaRecView — editor visual com entrada via chat (Recrutamento)
# ---------------------------------------------------------------------------

class EmbedInternaRecView(ui.View):
    def __init__(
        self,
        bot: discord.Client,
        owner_id: int,
        rec_config: dict,
        parent_view: "RecConfigView",
    ) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.rec_config = rec_config
        self.parent_view = parent_view
        self.ei_data: dict = _get_section_config(
            rec_config, "embed_interna", EMBED_INTERNA_DEFAULTS
        )
        self._bytes_imagem: bytes = b""
        self._filename_imagem: str = ""
        self._bytes_canto: bytes = b""
        self._filename_canto: str = ""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_aviso_embed("Apenas quem abriu este painel pode interagir."), ephemeral=True)
            return False
        return True

    def persist(self) -> None:
        _set_section_config(self.rec_config, "embed_interna", self.ei_data)

    def _montar_attachments(self) -> list[discord.File]:
        arquivos: list[discord.File] = []
        if self._bytes_imagem:
            arquivos.append(
                discord.File(
                    fp=__import__("io").BytesIO(self._bytes_imagem),
                    filename=self._filename_imagem,
                )
            )
        if self._bytes_canto:
            arquivos.append(
                discord.File(
                    fp=__import__("io").BytesIO(self._bytes_canto),
                    filename=self._filename_canto,
                )
            )
        return arquivos

    async def _atualizar_painel(self, interaction: discord.Interaction) -> None:
        embed = _build_embed_interna_preview(self.bot, self.ei_data, interaction.guild)
        arquivos = self._montar_attachments()
        try:
            await interaction.message.edit(embed=embed, view=self, attachments=arquivos)
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass

    @ui.button(label="Definir Título", style=discord.ButtonStyle.primary, row=0)
    async def btn_titulo(self, interaction: discord.Interaction, button: ui.Button) -> None:
        valor = await _ask_ei_texto_via_chat(interaction, self.bot, campo="Título")
        if valor is None:
            return
        self.ei_data["titulo"] = valor or None
        self.persist()
        await self._atualizar_painel(interaction)

    @ui.button(label="Definir Descrição", style=discord.ButtonStyle.primary, row=0)
    async def btn_descricao(self, interaction: discord.Interaction, button: ui.Button) -> None:
        valor = await _ask_ei_texto_via_chat(interaction, self.bot, campo="Descrição")
        if valor is None:
            return
        self.ei_data["descricao"] = valor or None
        self.persist()
        await self._atualizar_painel(interaction)

    @ui.button(label="Definir Imagem", style=discord.ButtonStyle.primary, row=0)
    async def btn_imagem(self, interaction: discord.Interaction, button: ui.Button) -> None:
        resultado = await _ask_ei_url_via_chat(interaction, self.bot, campo="Imagem")
        if resultado is None:
            return

        tipo, dados, filename = resultado

        if tipo == "__remover__":
            self.ei_data["imagem_url"] = None
            self._bytes_imagem = b""
            self._filename_imagem = ""
        elif tipo == "__bytes__":
            self._bytes_imagem = dados
            self._filename_imagem = filename
            self.ei_data["imagem_url"] = f"attachment://{filename}"
        else:
            self._bytes_imagem = b""
            self._filename_imagem = ""
            self.ei_data["imagem_url"] = tipo or None

        self.persist()
        await self._atualizar_painel(interaction)

    @ui.button(label="Definir Imagem de Canto", style=discord.ButtonStyle.primary, row=0)
    async def btn_imagem_canto(self, interaction: discord.Interaction, button: ui.Button) -> None:
        resultado = await _ask_ei_url_via_chat(interaction, self.bot, campo="Imagem de Canto")
        if resultado is None:
            return

        tipo, dados, filename = resultado

        if tipo == "__remover__":
            self.ei_data["imagem_canto_url"] = None
            self._bytes_canto = b""
            self._filename_canto = ""
        elif tipo == "__bytes__":
            self._bytes_canto = dados
            self._filename_canto = filename
            self.ei_data["imagem_canto_url"] = f"attachment://{filename}"
        else:
            self._bytes_canto = b""
            self._filename_canto = ""
            self.ei_data["imagem_canto_url"] = tipo or None

        self.persist()
        await self._atualizar_painel(interaction)

    @ui.button(label="Resetar Embed", style=discord.ButtonStyle.danger, row=1)
    async def btn_resetar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        self.ei_data = dict(EMBED_INTERNA_DEFAULTS)
        self._bytes_imagem = b""
        self._filename_imagem = ""
        self._bytes_canto = b""
        self._filename_canto = ""
        self.persist()
        embed = _build_embed_interna_preview(self.bot, self.ei_data, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self, attachments=[])

    @ui.button(label="Voltar", style=discord.ButtonStyle.success, row=1)
    async def btn_voltar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        embed = self.parent_view.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.parent_view, attachments=[])


# ---------------------------------------------------------------------------
# Modais auxiliares da MigConfigView
# ---------------------------------------------------------------------------

class CanaisModal(ui.Modal, title="Definir Canais"):
    canal_fichas = ui.TextInput(
        label="ID do canal de Fichas",
        placeholder="Ex: 123456789012345678",
        required=False,
        max_length=20,
    )
    canal_logs = ui.TextInput(
        label="ID do canal de Logs",
        placeholder="Ex: 123456789012345678",
        required=False,
        max_length=20,
    )

    def __init__(self, view: "MigConfigView") -> None:
        super().__init__()
        self.view_ref = view
        self.canal_fichas.default = (
            str(view.data["canal_fichas_id"]) if view.data.get("canal_fichas_id") else None
        )
        self.canal_logs.default = (
            str(view.data["canal_logs_id"]) if view.data.get("canal_logs_id") else None
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        for field, key in (
            (self.canal_fichas, "canal_fichas_id"),
            (self.canal_logs, "canal_logs_id"),
        ):
            raw = field.value.strip()
            if not raw:
                self.view_ref.data[key] = None
                continue
            if not raw.isdigit():
                await interaction.response.send_message(embed=_aviso_embed(f"'{raw}' não é um ID de canal válido."), ephemeral=True)
                return
            self.view_ref.data[key] = int(raw)

        self.view_ref.persist()
        embed = self.view_ref.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.view_ref)


# ---------------------------------------------------------------------------
# Modais auxiliares da RecConfigView
# ---------------------------------------------------------------------------

class CanaisRecModal(ui.Modal, title="Definir Canais"):
    canal_fichas = ui.TextInput(
        label="ID do canal de Fichas",
        placeholder="Ex: 123456789012345678",
        required=False,
        max_length=20,
    )
    canal_logs = ui.TextInput(
        label="ID do canal de Logs",
        placeholder="Ex: 123456789012345678",
        required=False,
        max_length=20,
    )

    def __init__(self, view: "RecConfigView") -> None:
        super().__init__()
        self.view_ref = view
        self.canal_fichas.default = (
            str(view.data["canal_fichas_id"]) if view.data.get("canal_fichas_id") else None
        )
        self.canal_logs.default = (
            str(view.data["canal_logs_id"]) if view.data.get("canal_logs_id") else None
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        for field, key in (
            (self.canal_fichas, "canal_fichas_id"),
            (self.canal_logs, "canal_logs_id"),
        ):
            raw = field.value.strip()
            if not raw:
                self.view_ref.data[key] = None
                continue
            if not raw.isdigit():
                await interaction.response.send_message(embed=_aviso_embed(f"'{raw}' não é um ID de canal válido."), ephemeral=True)
                return
            self.view_ref.data[key] = int(raw)

        self.view_ref.persist()
        embed = self.view_ref.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.view_ref)


def _build_definir_pontos_embed(
    bot: discord.Client,
    acao: str = "migração",
    guild: discord.Guild | None = None,
) -> discord.Embed:
    embed = discord.Embed(title="Definir Pontos", color=COR_PAINEL)
    bot_avatar = bot.user.display_avatar.url if bot.user else None
    embed.set_author(name="Definir Pontos", icon_url=bot_avatar)
    embed.set_thumbnail(url=bot_avatar)
    embed.add_field(
        name="Digite o número de pontos que a pessoa ganhará por {}:".format(acao),
        value="\u200b",
        inline=False,
    )
    embed.add_field(
        name="Observações:",
        value=(
            "- Digite apenas números inteiros\n"
            "- Exemplo: `10` , `25` , `50`\n"
            "- Você tem 2 minutos para responder"
        ),
        inline=False,
    )
    footer_icon = bot.user.display_avatar.url if bot.user else None
    embed.set_footer(text=guild.name if guild else "", icon_url=footer_icon)
    embed.timestamp = _dt.datetime.now()
    return embed


async def _ask_pontos_via_chat(
    interaction: discord.Interaction,
    bot: discord.Client,
    *,
    acao: str = "migração",
) -> int | None:
    embed = _build_definir_pontos_embed(bot, acao=acao, guild=interaction.guild)
    await interaction.response.send_message(embed=embed, ephemeral=True)

    def check(msg: discord.Message) -> bool:
        return (
            msg.author.id == interaction.user.id
            and msg.channel.id == interaction.channel.id
        )

    try:
        resposta = await bot.wait_for("message", check=check, timeout=120)
    except TimeoutError:
        await interaction.followup.send(embed=_aviso_embed("Tempo esgotado. Clique novamente em **Definir Pontos** para tentar de novo."),
            ephemeral=True)
        return None

    conteudo = resposta.content.strip()

    try:
        await resposta.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass

    if not conteudo.isdigit():
        await interaction.followup.send(embed=_aviso_embed(f"'{conteudo}' não é um número inteiro válido. Clique em **Definir Pontos** novamente."),
            ephemeral=True)
        return None

    return int(conteudo)


class CargosAutorizadosSelect(ui.RoleSelect):
    def __init__(self, view: "MigConfigView") -> None:
        super().__init__(
            placeholder="Selecione os cargos autorizados",
            min_values=0,
            max_values=25,
        )
        self.view_ref = view

    async def callback(self, interaction: discord.Interaction) -> None:
        self.view_ref.data["cargos_autorizados"] = [role.id for role in self.values]
        self.view_ref.persist()
        await interaction.response.edit_message(
            embed=_dropdown_embed("Cargos autorizados atualizados."),
            view=None,
        )


class CargosMigracaoSelect(ui.RoleSelect):
    def __init__(self, view: "MigConfigView") -> None:
        super().__init__(
            placeholder="Selecione os cargos de Migração",
            min_values=0,
            max_values=25,
        )
        self.view_ref = view

    async def callback(self, interaction: discord.Interaction) -> None:
        self.view_ref.data["cargos_migracao"] = [role.id for role in self.values]
        self.view_ref.persist()
        await interaction.response.edit_message(
            embed=_dropdown_embed("Cargos de Migração atualizados."),
            view=None,
        )


class CargosAutorizadosRecSelect(ui.RoleSelect):
    def __init__(self, view: "RecConfigView") -> None:
        super().__init__(
            placeholder="Selecione os cargos autorizados",
            min_values=0,
            max_values=25,
        )
        self.view_ref = view

    async def callback(self, interaction: discord.Interaction) -> None:
        self.view_ref.data["cargos_autorizados"] = [role.id for role in self.values]
        self.view_ref.persist()
        await interaction.response.edit_message(
            embed=_dropdown_embed("Cargos autorizados atualizados."),
            view=None,
        )


class CargosRecrutamentoSelect(ui.RoleSelect):
    def __init__(self, view: "RecConfigView") -> None:
        super().__init__(
            placeholder="Selecione os cargos de Recrutamento",
            min_values=0,
            max_values=25,
        )
        self.view_ref = view

    async def callback(self, interaction: discord.Interaction) -> None:
        self.view_ref.data["cargos_recrutamento"] = [role.id for role in self.values]
        self.view_ref.persist()
        await interaction.response.edit_message(
            embed=_dropdown_embed("Cargos de Recrutamento atualizados."),
            view=None,
        )


class RoleSelectView(ui.View):
    def __init__(self, parent_view: ui.View, select: ui.RoleSelect, owner_id: int | None = None) -> None:
        super().__init__(timeout=180)
        self.add_item(select)
        self.owner_id = owner_id if owner_id is not None else getattr(parent_view, "owner_id", None)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.owner_id is not None and interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                embed=_aviso_embed("Apenas quem abriu este painel pode interagir."),
                ephemeral=True,
            )
            return False
        return True


class TopicoModal(ui.Modal, title="Definir Tópico"):
    topico_id = ui.TextInput(
        label="ID do tópico (thread)",
        placeholder="Ex: 123456789012345678",
        required=True,
        max_length=20,
    )

    def __init__(self, view: "MigConfigView") -> None:
        super().__init__()
        self.view_ref = view
        if view.data.get("topico_id"):
            self.topico_id.default = str(view.data["topico_id"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.topico_id.value.strip()
        if not raw.isdigit():
            await interaction.response.send_message(embed=_aviso_embed("ID inválido."), ephemeral=True)
            return
        self.view_ref.data["modo"] = "topico"
        self.view_ref.data["topico_id"] = int(raw)
        self.view_ref.data["categoria_id"] = None
        self.view_ref.persist()
        embed = self.view_ref.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.view_ref)


class CategoriaModal(ui.Modal, title="Definir Categoria"):
    categoria_id = ui.TextInput(
        label="ID da categoria",
        placeholder="Ex: 123456789012345678",
        required=True,
        max_length=20,
    )

    def __init__(self, view: "MigConfigView") -> None:
        super().__init__()
        self.view_ref = view
        if view.data.get("categoria_id"):
            self.categoria_id.default = str(view.data["categoria_id"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.categoria_id.value.strip()
        if not raw.isdigit():
            await interaction.response.send_message(embed=_aviso_embed("ID inválido."), ephemeral=True)
            return
        self.view_ref.data["modo"] = "categoria"
        self.view_ref.data["categoria_id"] = int(raw)
        self.view_ref.data["topico_id"] = None
        self.view_ref.persist()
        embed = self.view_ref.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.view_ref)


class TopicoRecModal(ui.Modal, title="Definir Tópico"):
    topico_id = ui.TextInput(
        label="ID do tópico (thread)",
        placeholder="Ex: 123456789012345678",
        required=True,
        max_length=20,
    )

    def __init__(self, view: "RecConfigView") -> None:
        super().__init__()
        self.view_ref = view
        if view.data.get("topico_id"):
            self.topico_id.default = str(view.data["topico_id"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.topico_id.value.strip()
        if not raw.isdigit():
            await interaction.response.send_message(embed=_aviso_embed("ID inválido."), ephemeral=True)
            return
        self.view_ref.data["modo"] = "topico"
        self.view_ref.data["topico_id"] = int(raw)
        self.view_ref.data["categoria_id"] = None
        self.view_ref.persist()
        embed = self.view_ref.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.view_ref)


class CategoriaRecModal(ui.Modal, title="Definir Categoria"):
    categoria_id = ui.TextInput(
        label="ID da categoria",
        placeholder="Ex: 123456789012345678",
        required=True,
        max_length=20,
    )

    def __init__(self, view: "RecConfigView") -> None:
        super().__init__()
        self.view_ref = view
        if view.data.get("categoria_id"):
            self.categoria_id.default = str(view.data["categoria_id"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.categoria_id.value.strip()
        if not raw.isdigit():
            await interaction.response.send_message(embed=_aviso_embed("ID inválido."), ephemeral=True)
            return
        self.view_ref.data["modo"] = "categoria"
        self.view_ref.data["categoria_id"] = int(raw)
        self.view_ref.data["topico_id"] = None
        self.view_ref.persist()
        embed = self.view_ref.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.view_ref)


class ModoView(ui.View):
    def __init__(self, mig_view: "MigConfigView") -> None:
        super().__init__(timeout=180)
        self.mig_view = mig_view

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.mig_view.owner_id:
            await interaction.response.send_message(embed=_aviso_embed("Apenas quem abriu este painel pode interagir."), ephemeral=True)
            return False
        return True

    @ui.button(label="Modo Tópico", style=discord.ButtonStyle.primary)
    async def modo_topico(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_modal(TopicoModal(self.mig_view))

    @ui.button(label="Modo Categoria", style=discord.ButtonStyle.primary)
    async def modo_categoria(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_modal(CategoriaModal(self.mig_view))

    @ui.button(label="Voltar", style=discord.ButtonStyle.secondary)
    async def voltar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        embed = self.mig_view.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.mig_view)


class ModoRecView(ui.View):
    def __init__(self, rec_view: "RecConfigView") -> None:
        super().__init__(timeout=180)
        self.rec_view = rec_view

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.rec_view.owner_id:
            await interaction.response.send_message(embed=_aviso_embed("Apenas quem abriu este painel pode interagir."), ephemeral=True)
            return False
        return True

    @ui.button(label="Modo Tópico", style=discord.ButtonStyle.primary)
    async def modo_topico(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_modal(TopicoRecModal(self.rec_view))

    @ui.button(label="Modo Categoria", style=discord.ButtonStyle.primary)
    async def modo_categoria(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_modal(CategoriaRecModal(self.rec_view))

    @ui.button(label="Voltar", style=discord.ButtonStyle.secondary)
    async def voltar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        embed = self.rec_view.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.rec_view)


# ---------------------------------------------------------------------------
# MigConfigView — sub-painel de Migração
# ---------------------------------------------------------------------------

class MigConfigView(ui.View):
    def __init__(
        self,
        bot: discord.Client,
        owner_id: int,
        module_slug: str,
        config: dict,
        parent_view: "ConfigView",
    ) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.config = config
        self.parent_view = parent_view
        self.data = _get_section_config(config, "Migração", MIG_DEFAULTS)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_aviso_embed("Apenas quem abriu este painel pode interagir."), ephemeral=True)
            return False
        return True

    def persist(self) -> None:
        _set_section_config(self.config, "Migração", self.data)

    def build_embed(self, guild: discord.Guild) -> discord.Embed:
        return _build_mig_embed(guild, self.bot, self.data)

    def refresh_main_view(self) -> "MigConfigView":
        return self

    @ui.button(label="Voltar", style=discord.ButtonStyle.primary, row=0)
    async def voltar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        embed = await build_panel(interaction.guild, self.bot, self.config)
        await interaction.response.edit_message(embed=embed, view=self.parent_view)

    @ui.button(label="Cargos autorizados", style=discord.ButtonStyle.secondary, row=0)
    async def cargos_autorizados(self, interaction: discord.Interaction, button: ui.Button) -> None:
        view = RoleSelectView(self, CargosAutorizadosSelect(self))
        await interaction.response.send_message(
            embed=_dropdown_embed("Selecione os cargos **autorizados** a gerenciar migrações:"),
            view=view,
            ephemeral=True,
        )

    @ui.button(label="Cargos Migração", style=discord.ButtonStyle.secondary, row=0)
    async def cargos_migracao(self, interaction: discord.Interaction, button: ui.Button) -> None:
        view = RoleSelectView(self, CargosMigracaoSelect(self))
        await interaction.response.send_message(
            embed=_dropdown_embed("Selecione os cargos concedidos após a **migração**:"),
            view=view,
            ephemeral=True,
        )

    @ui.button(label="Definir Canais", style=discord.ButtonStyle.secondary, row=0)
    async def definir_canais(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_modal(CanaisModal(self))

    @ui.button(label="Usar tópico/canal", style=discord.ButtonStyle.secondary, row=0)
    async def usar_topico_canal(self, interaction: discord.Interaction, button: ui.Button) -> None:
        embed = discord.Embed(
            title="Escolha o modo de organização",
            description=(
                "**Modo Tópico** — cada solicitação aprovada gera uma thread automática "
                "em um canal definido.\n\n"
                "**Modo Categoria** — cada solicitação aprovada gera um ticket (canal) "
                "dentro de uma categoria definida.\n\n"
                "Apenas um modo pode estar ativo por vez. Escolher um substitui o outro."
            ),
            color=COR_PAINEL,
        )
        await interaction.response.edit_message(embed=embed, view=ModoView(self))

    @ui.button(label="Listar Cargos", style=discord.ButtonStyle.secondary, row=1)
    async def listar_cargos(self, interaction: discord.Interaction, button: ui.Button) -> None:
        embed = discord.Embed(title="Cargos configurados", color=discord.Color.from_str("#ffffff"))
        embed.add_field(
            name="Cargos autorizados",
            value=_fmt_roles(self.data["cargos_autorizados"], interaction.guild),
            inline=False,
        )
        embed.add_field(
            name="Cargos Migração",
            value=_fmt_roles(self.data["cargos_migracao"], interaction.guild),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @ui.button(label="Definir Pontos", style=discord.ButtonStyle.secondary, row=1)
    async def definir_pontos(self, interaction: discord.Interaction, button: ui.Button) -> None:
        valor = await _ask_pontos_via_chat(interaction, self.bot, acao="migração")
        if valor is None:
            return

        self.data["pontos_mig"] = valor
        self.persist()

        embed = self.build_embed(interaction.guild)
        await interaction.followup.send(embed=_aviso_embed(f"Pontos por migração definidos como **{valor}**."), ephemeral=True)
        try:
            await interaction.message.edit(embed=embed, view=self)
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass

    @ui.button(label="Embed Interna", style=discord.ButtonStyle.primary, row=1)
    async def embed_interna(self, interaction: discord.Interaction, button: ui.Button) -> None:
        view = EmbedInternaView(
            bot=self.bot,
            owner_id=self.owner_id,
            mig_config=self.data,
            parent_view=self,
        )
        embed = _build_embed_interna_preview(self.bot, view.ei_data, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=view)

    @ui.button(label="Definir Perguntas", style=discord.ButtonStyle.primary, row=1)
    async def definir_perguntas(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_modal(DefinirPerguntasModal(self))

    @ui.button(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=1)
    async def resetar_tudo(self, interaction: discord.Interaction, button: ui.Button) -> None:
        self.data = dict(MIG_DEFAULTS)
        self.persist()
        embed = self.build_embed(interaction.guild)
        await interaction.response.edit_message(content=None, embed=embed, view=self)


# ---------------------------------------------------------------------------
# RecConfigView — sub-painel de Recrutamento
# ---------------------------------------------------------------------------

class RecConfigView(ui.View):
    def __init__(
        self,
        bot: discord.Client,
        owner_id: int,
        module_slug: str,
        config: dict,
        parent_view: "ConfigView",
    ) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.config = config
        self.parent_view = parent_view
        self.data = _get_section_config(config, "Recrutamento", REC_DEFAULTS)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_aviso_embed("Apenas quem abriu este painel pode interagir."), ephemeral=True)
            return False
        return True

    def persist(self) -> None:
        _set_section_config(self.config, "Recrutamento", self.data)

    def build_embed(self, guild: discord.Guild) -> discord.Embed:
        return _build_rec_embed(guild, self.bot, self.data)

    def refresh_main_view(self) -> "RecConfigView":
        return self

    @ui.button(label="Voltar", style=discord.ButtonStyle.primary, row=0)
    async def voltar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        embed = await build_panel(interaction.guild, self.bot, self.config)
        await interaction.response.edit_message(embed=embed, view=self.parent_view)

    @ui.button(label="Cargos autorizados", style=discord.ButtonStyle.secondary, row=0)
    async def cargos_autorizados(self, interaction: discord.Interaction, button: ui.Button) -> None:
        view = RoleSelectView(self, CargosAutorizadosRecSelect(self))
        await interaction.response.send_message(
            embed=_dropdown_embed("Selecione os cargos **autorizados** a gerenciar recrutamentos:"),
            view=view,
            ephemeral=True,
        )

    @ui.button(label="Cargos Recrutamento", style=discord.ButtonStyle.secondary, row=0)
    async def cargos_recrutamento(self, interaction: discord.Interaction, button: ui.Button) -> None:
        view = RoleSelectView(self, CargosRecrutamentoSelect(self))
        await interaction.response.send_message(
            embed=_dropdown_embed("Selecione os cargos concedidos após o **recrutamento**:"),
            view=view,
            ephemeral=True,
        )

    @ui.button(label="Definir Canais", style=discord.ButtonStyle.secondary, row=0)
    async def definir_canais(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_modal(CanaisRecModal(self))

    @ui.button(label="Usar tópico/canal", style=discord.ButtonStyle.secondary, row=0)
    async def usar_topico_canal(self, interaction: discord.Interaction, button: ui.Button) -> None:
        embed = discord.Embed(
            title="Escolha o modo de organização",
            description=(
                "**Modo Tópico** — cada solicitação aprovada gera uma thread automática "
                "em um canal definido.\n\n"
                "**Modo Categoria** — cada solicitação aprovada gera um ticket (canal) "
                "dentro de uma categoria definida.\n\n"
                "Apenas um modo pode estar ativo por vez. Escolher um substitui o outro."
            ),
            color=COR_PAINEL,
        )
        await interaction.response.edit_message(embed=embed, view=ModoRecView(self))

    @ui.button(label="Listar Cargos", style=discord.ButtonStyle.secondary, row=1)
    async def listar_cargos(self, interaction: discord.Interaction, button: ui.Button) -> None:
        embed = discord.Embed(title="Cargos configurados", color=discord.Color.from_str("#ffffff"))
        embed.add_field(
            name="Cargos autorizados",
            value=_fmt_roles(self.data["cargos_autorizados"], interaction.guild),
            inline=False,
        )
        embed.add_field(
            name="Cargos Recrutamento",
            value=_fmt_roles(self.data["cargos_recrutamento"], interaction.guild),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @ui.button(label="Definir Pontos", style=discord.ButtonStyle.secondary, row=1)
    async def definir_pontos(self, interaction: discord.Interaction, button: ui.Button) -> None:
        valor = await _ask_pontos_via_chat(interaction, self.bot, acao="recrutamento")
        if valor is None:
            return

        self.data["pontos_rec"] = valor
        self.persist()

        embed = self.build_embed(interaction.guild)
        await interaction.followup.send(embed=_aviso_embed(f"Pontos por recrutamento definidos como **{valor}**."), ephemeral=True)
        try:
            await interaction.message.edit(embed=embed, view=self)
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass

    @ui.button(label="Embed Interna", style=discord.ButtonStyle.primary, row=1)
    async def embed_interna(self, interaction: discord.Interaction, button: ui.Button) -> None:
        view = EmbedInternaRecView(
            bot=self.bot,
            owner_id=self.owner_id,
            rec_config=self.data,
            parent_view=self,
        )
        embed = _build_embed_interna_preview(self.bot, view.ei_data, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=view)

    @ui.button(label="Definir Perguntas", style=discord.ButtonStyle.primary, row=1)
    async def definir_perguntas(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_modal(DefinirPerguntasModal(self))

    @ui.button(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=1)
    async def resetar_tudo(self, interaction: discord.Interaction, button: ui.Button) -> None:
        self.data = dict(REC_DEFAULTS)
        self.persist()
        embed = self.build_embed(interaction.guild)
        await interaction.response.edit_message(content=None, embed=embed, view=self)


# ---------------------------------------------------------------------------
# Modal: Definir Perguntas
# ---------------------------------------------------------------------------

class DefinirPerguntasModal(ui.Modal, title="Definir Perguntas da Ficha"):
    pergunta_1 = ui.TextInput(label="Pergunta 1", required=False, max_length=100)
    pergunta_2 = ui.TextInput(label="Pergunta 2", required=False, max_length=100)
    pergunta_3 = ui.TextInput(label="Pergunta 3", required=False, max_length=100)
    pergunta_4 = ui.TextInput(label="Pergunta 4", required=False, max_length=100)
    pergunta_5 = ui.TextInput(label="Pergunta 5", required=False, max_length=100)

    def __init__(self, view: "MigConfigView | RecConfigView") -> None:
        super().__init__()
        self.view_ref = view
        perguntas_atuais = list(view.data.get("perguntas") or [])
        campos = [
            self.pergunta_1,
            self.pergunta_2,
            self.pergunta_3,
            self.pergunta_4,
            self.pergunta_5,
        ]
        for campo, valor in zip(campos, perguntas_atuais):
            campo.default = valor

    async def on_submit(self, interaction: discord.Interaction) -> None:
        campos = [
            self.pergunta_1,
            self.pergunta_2,
            self.pergunta_3,
            self.pergunta_4,
            self.pergunta_5,
        ]
        novas_perguntas = [c.value.strip() for c in campos if c.value and c.value.strip()]

        if not novas_perguntas:
            await interaction.response.send_message(embed=_aviso_embed("Defina ao menos 1 pergunta para a ficha."), ephemeral=True)
            return

        self.view_ref.data["perguntas"] = novas_perguntas
        self.view_ref.persist()
        embed = self.view_ref.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.view_ref)


# ---------------------------------------------------------------------------
# View principal
# ---------------------------------------------------------------------------

class ConfigView(ui.View):
    def __init__(self, bot: discord.Client, owner_id: int, module_slug: str) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.section = SECTION
        self.title = TITLE
        self.description = DESCRIPTION
        self.defaults = DEFAULTS
        self.config: dict = {}
        self.data = dict(DEFAULTS)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_aviso_embed("Apenas quem abriu este painel pode interagir."), ephemeral=True)
            return False
        return True

    @ui.button(label="Voltar", style=discord.ButtonStyle.primary, row=0)
    async def voltar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_message(embed=_aviso_embed("Voltando ao menu principal..."), ephemeral=True)

    @ui.button(label="Configurar Mig", style=discord.ButtonStyle.secondary, row=0)
    async def configurar_mig(self, interaction: discord.Interaction, button: ui.Button) -> None:
        mig_view = MigConfigView(
            self.bot,
            self.owner_id,
            self.module_slug,
            self.config,
            parent_view=self,
        )
        embed = mig_view.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=mig_view)

    @ui.button(label="Configurar Rec", style=discord.ButtonStyle.secondary, row=0)
    async def configurar_rec(self, interaction: discord.Interaction, button: ui.Button) -> None:
        rec_view = RecConfigView(
            self.bot,
            self.owner_id,
            self.module_slug,
            self.config,
            parent_view=self,
        )
        embed = rec_view.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=rec_view)

    @ui.button(label="Embed Painel", style=discord.ButtonStyle.success, row=0)
    async def embed_painel(self, interaction: discord.Interaction, button: ui.Button) -> None:
        preview_view = PainelPreviewView(
            bot=self.bot,
            owner_id=self.owner_id,
            config=self.config,
            parent_view=self,
        )
        embed = _build_embed_painel_preview(self.bot, preview_view.ep_data, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=preview_view)

    @ui.button(label="Resets", style=discord.ButtonStyle.danger, row=0)
    async def resets(self, interaction: discord.Interaction, button: ui.Button) -> None:
        self.data = dict(DEFAULTS)
        _set_section_config(self.config, SECTION, self.data)
        embed = await build_panel(interaction.guild, self.bot, self.config)
        await interaction.response.edit_message(embed=embed, view=self)


# ---------------------------------------------------------------------------
# Helpers de área
# ---------------------------------------------------------------------------

def _area_defaults(area: str) -> dict:
    return MIG_DEFAULTS if area == AREA_MIGRACAO else REC_DEFAULTS


def _get_area_data(config: dict, area: str) -> dict:
    info = AREA_INFO[area]
    return _get_section_config(config, info["secao"], _area_defaults(area))


def _set_area_data(config: dict, area: str, data: dict) -> None:
    info = AREA_INFO[area]
    _set_section_config(config, info["secao"], data)


def _build_area_embed(guild: discord.Guild, bot: discord.Client, area: str, data: dict) -> discord.Embed:
    if area == AREA_MIGRACAO:
        return _build_mig_embed(guild, bot, data)
    return _build_rec_embed(guild, bot, data)


# ---------------------------------------------------------------------------
# Preview do "Embed Painel"
# ---------------------------------------------------------------------------

class PainelPreviewView(ui.View):
    def __init__(
        self,
        bot: discord.Client,
        owner_id: int,
        config: dict,
        parent_view: "ConfigView",
    ) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.config = config
        self.parent_view = parent_view
        self.ep_data: dict = _get_section_config(config, "embed_painel", EMBED_PAINEL_DEFAULTS)
        self._bytes_imagem: bytes = b""
        self._filename_imagem: str = ""
        self._bytes_canto: bytes = b""
        self._filename_canto: str = ""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                embed=_aviso_embed("Apenas quem abriu este painel pode interagir."),
                ephemeral=True,
            )
            return False
        return True

    def persist(self) -> None:
        _set_section_config(self.config, "embed_painel", self.ep_data)

    def _montar_attachments(self) -> list[discord.File]:
        arquivos: list[discord.File] = []
        if self._bytes_imagem:
            arquivos.append(
                discord.File(
                    fp=__import__("io").BytesIO(self._bytes_imagem),
                    filename=self._filename_imagem,
                )
            )
        if self._bytes_canto:
            arquivos.append(
                discord.File(
                    fp=__import__("io").BytesIO(self._bytes_canto),
                    filename=self._filename_canto,
                )
            )
        return arquivos

    async def _atualizar_painel(self, interaction: discord.Interaction) -> None:
        embed = _build_embed_painel_preview(self.bot, self.ep_data, interaction.guild)
        arquivos = self._montar_attachments()
        try:
            await interaction.message.edit(embed=embed, view=self, attachments=arquivos)
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass

    @ui.button(label="Definir Título", style=discord.ButtonStyle.primary, row=0)
    async def btn_titulo(self, interaction: discord.Interaction, button: ui.Button) -> None:
        valor = await _ask_ei_texto_via_chat(interaction, self.bot, campo="Título")
        if valor is None:
            return
        self.ep_data["titulo"] = valor or None
        self.persist()
        await self._atualizar_painel(interaction)

    @ui.button(label="Definir Descrição", style=discord.ButtonStyle.primary, row=0)
    async def btn_descricao(self, interaction: discord.Interaction, button: ui.Button) -> None:
        valor = await _ask_ei_texto_via_chat(interaction, self.bot, campo="Descrição")
        if valor is None:
            return
        self.ep_data["descricao"] = valor or None
        self.persist()
        await self._atualizar_painel(interaction)

    @ui.button(label="Definir Imagem", style=discord.ButtonStyle.primary, row=0)
    async def btn_imagem(self, interaction: discord.Interaction, button: ui.Button) -> None:
        resultado = await _ask_ei_url_via_chat(interaction, self.bot, campo="Imagem")
        if resultado is None:
            return

        tipo, dados, filename = resultado

        if tipo == "__remover__":
            self.ep_data["imagem_url"] = None
            self._bytes_imagem = b""
            self._filename_imagem = ""
        elif tipo == "__bytes__":
            self._bytes_imagem = dados
            self._filename_imagem = filename
            self.ep_data["imagem_url"] = f"attachment://{filename}"
        else:
            self._bytes_imagem = b""
            self._filename_imagem = ""
            self.ep_data["imagem_url"] = tipo or None

        self.persist()
        await self._atualizar_painel(interaction)

    @ui.button(label="Definir Imagem de Canto", style=discord.ButtonStyle.primary, row=0)
    async def btn_imagem_canto(self, interaction: discord.Interaction, button: ui.Button) -> None:
        resultado = await _ask_ei_url_via_chat(interaction, self.bot, campo="Imagem de Canto")
        if resultado is None:
            return

        tipo, dados, filename = resultado

        if tipo == "__remover__":
            self.ep_data["imagem_canto_url"] = None
            self._bytes_canto = b""
            self._filename_canto = ""
        elif tipo == "__bytes__":
            self._bytes_canto = dados
            self._filename_canto = filename
            self.ep_data["imagem_canto_url"] = f"attachment://{filename}"
        else:
            self._bytes_canto = b""
            self._filename_canto = ""
            self.ep_data["imagem_canto_url"] = tipo or None

        self.persist()
        await self._atualizar_painel(interaction)

    @ui.button(label="Enviar Painel", style=discord.ButtonStyle.success, row=1)
    async def enviar_painel(self, interaction: discord.Interaction, button: ui.Button) -> None:
        view = EnviarPainelChannelView(self)
        embed = _dropdown_embed("Selecione o canal onde o painel público será enviado:")
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @ui.button(label="Resetar Embed", style=discord.ButtonStyle.danger, row=1)
    async def btn_resetar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        self.ep_data = dict(EMBED_PAINEL_DEFAULTS)
        self._bytes_imagem = b""
        self._filename_imagem = ""
        self._bytes_canto = b""
        self._filename_canto = ""
        self.persist()
        embed = _build_embed_painel_preview(self.bot, self.ep_data, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self, attachments=[])

    @ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        embed = await build_panel(interaction.guild, self.bot, self.config)
        await interaction.response.edit_message(embed=embed, view=self.parent_view, attachments=[])


class EnviarPainelChannelSelect(ui.ChannelSelect):
    def __init__(self, preview_view: PainelPreviewView) -> None:
        super().__init__(
            placeholder="Selecione o canal de destino",
            min_values=1,
            max_values=1,
            channel_types=[discord.ChannelType.text],
        )
        self.preview_view = preview_view

    async def callback(self, interaction: discord.Interaction) -> None:
        canal = self.values[0]
        canal_resolvido = canal.resolve() or await canal.fetch()

        preview_view = self.preview_view
        embed = _build_embed_painel_preview(preview_view.bot, preview_view.ep_data, interaction.guild)
        arquivos = preview_view._montar_attachments()
        public_view = PainelPublicoView(bot=preview_view.bot, config=preview_view.config)

        try:
            await canal_resolvido.send(embed=embed, view=public_view, files=arquivos)
        except (discord.Forbidden, discord.HTTPException) as exc:
            await interaction.response.edit_message(
                embed=_aviso_embed(f"Não foi possível enviar o painel em {canal.mention}: `{exc}`"),
                view=None,
            )
            return

        confirmacao = _aviso_embed(f"Painel enviado em {canal.mention}.")
        await interaction.response.edit_message(embed=confirmacao, view=None)


class EnviarPainelChannelView(ui.View):
    def __init__(self, preview_view: PainelPreviewView) -> None:
        super().__init__(timeout=180)
        self.preview_view = preview_view
        self.add_item(EnviarPainelChannelSelect(preview_view))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.preview_view.owner_id:
            await interaction.response.send_message(
                embed=_aviso_embed("Apenas quem abriu este painel pode interagir."),
                ephemeral=True,
            )
            return False
        return True


# ---------------------------------------------------------------------------
# Painel Público — dropdown Migração / Recrutamento
# ---------------------------------------------------------------------------

class PainelAreaSelect(ui.Select):
    def __init__(self, config: dict) -> None:
        options = [
            discord.SelectOption(
                label="Migração",
                value=AREA_MIGRACAO,
                description="Solicitar migração para o servidor",
            ),
            discord.SelectOption(
                label="Recrutamento",
                value=AREA_RECRUTAMENTO,
                description="Solicitar recrutamento para a staff",
            ),
        ]
        super().__init__(
            placeholder="Selecione uma opção...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="painel_publico_area_select",
        )
        self.config = config

    async def callback(self, interaction: discord.Interaction) -> None:
        area = self.values[0]
        data = _get_area_data(self.config, area)
        perguntas = list(data.get("perguntas") or [])

        if not perguntas:
            await interaction.response.send_message(embed=_aviso_embed("Esta área ainda não possui perguntas configuradas. "
                "Peça para a staff configurar em **Definir Perguntas**."),
                ephemeral=True)
            return

        modal = FichaModal(area=area, config=self.config, perguntas=perguntas, bot=interaction.client)
        await interaction.response.send_modal(modal)


class PainelPublicoView(ui.View):
    def __init__(self, bot: discord.Client, config: dict) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.config = config
        self.add_item(PainelAreaSelect(config))


# ---------------------------------------------------------------------------
# FichaModal — formulário dinâmico preenchido pelo usuário comum
# ---------------------------------------------------------------------------

class FichaModal(ui.Modal):
    def __init__(self, *, area: str, config: dict, perguntas: list[str], bot: discord.Client) -> None:
        info = AREA_INFO[area]
        super().__init__(title=f"Ficha de {info['rotulo']}")
        self.area = area
        self.config = config
        self.bot = bot
        self.perguntas = perguntas[:MAX_PERGUNTAS]
        self._inputs: list[ui.TextInput] = []

        for pergunta in self.perguntas:
            campo = ui.TextInput(
                label=pergunta[:45],
                required=True,
                max_length=1000,
                style=discord.TextStyle.paragraph,
            )
            self._inputs.append(campo)
            self.add_item(campo)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        info = AREA_INFO[self.area]
        data = _get_area_data(self.config, self.area)

        canal_fichas_id = data.get("canal_fichas_id")
        if not canal_fichas_id:
            await interaction.response.send_message(embed=_aviso_embed("O canal de análise de fichas ainda não foi configurado pela staff."),
                ephemeral=True)
            return

        canal_fichas = interaction.guild.get_channel(canal_fichas_id)
        if canal_fichas is None:
            await interaction.response.send_message(embed=_aviso_embed("O canal de análise configurado não foi encontrado."),
                ephemeral=True)
            return

        respostas = {
            pergunta: campo.value.strip()
            for pergunta, campo in zip(self.perguntas, self._inputs)
        }

        embed = _build_ficha_embed(
            bot=self.bot,
            area=self.area,
            membro=interaction.user,
            respostas=respostas,
            guild=interaction.guild,
        )

        ficha_view = FichaDecisaoView(area=self.area, config=self.config)

        try:
            ficha_msg = await canal_fichas.send(embed=embed, view=ficha_view)
        except (discord.Forbidden, discord.HTTPException) as exc:
            await interaction.response.send_message(embed=_aviso_embed(f"Não foi possível enviar a ficha para análise: `{exc}`"),
                ephemeral=True)
            return

        FICHAS_PENDENTES[ficha_msg.id] = {
            "area": self.area,
            "membro_id": interaction.user.id,
            "respostas": respostas,
        }

        await interaction.response.send_message(embed=_aviso_embed(f"Sua ficha de **{info['rotulo']}** foi enviada para análise. "
            "Você será notificado por mensagem privada assim que houver uma decisão."),
            ephemeral=True)


def _build_ficha_embed(
    bot: discord.Client,
    area: str,
    membro: discord.abc.User,
    respostas: dict[str, str],
    guild: discord.Guild | None = None,
) -> discord.Embed:
    info = AREA_INFO[area]
    bot_avatar = bot.user.display_avatar.url if bot.user else None

    embed = discord.Embed(title=info["rotulo"], color=COR_PAINEL)
    embed.set_author(name=info["rotulo"], icon_url=bot_avatar)
    embed.set_thumbnail(url=membro.display_avatar.url)

    embed.add_field(
        name="Membro:",
        value=f"Tag: {membro}\nID: {membro.id}",
        inline=False,
    )

    for pergunta, resposta in respostas.items():
        embed.add_field(name=f"{pergunta}:", value=resposta or "N/A", inline=False)

    embed.add_field(
        name=f"Clique para ser redirecionado ao perfil do(a) {membro.display_name}",
        value=f"[Clique Aqui]({membro.jump_url if hasattr(membro, 'jump_url') else 'https://discord.com'})",
        inline=False,
    )

    embed.set_footer(text=guild.name if guild else "", icon_url=bot_avatar)
    embed.timestamp = _dt.datetime.now()
    return embed


# ---------------------------------------------------------------------------
# FichaDecisaoView — botões Aceitar / Recusar na própria ficha
# ---------------------------------------------------------------------------

class FichaDecisaoView(ui.View):
    def __init__(self, area: str, config: dict) -> None:
        super().__init__(timeout=None)
        self.area = area
        self.config = config

    def _tem_permissao(self, member: discord.Member) -> bool:
        data = _get_area_data(self.config, self.area)
        cargos_autorizados = set(data.get("cargos_autorizados") or [])
        if not cargos_autorizados:
            return member.guild_permissions.manage_guild
        member_role_ids = {role.id for role in member.roles}
        return bool(cargos_autorizados & member_role_ids)

    async def _checar_permissao(self, interaction: discord.Interaction) -> bool:
        if not isinstance(interaction.user, discord.Member) or not self._tem_permissao(interaction.user):
            await interaction.response.send_message(embed=_aviso_embed("Você não possui um cargo autorizado para analisar esta ficha."),
                ephemeral=True)
            return False
        return True

    @ui.button(label="Aceitar", style=discord.ButtonStyle.success, custom_id="ficha_aceitar")
    async def aceitar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        if not await self._checar_permissao(interaction):
            return

        ficha = FICHAS_PENDENTES.pop(interaction.message.id, None)
        if ficha is None:
            await interaction.response.send_message(embed=_aviso_embed("Esta ficha já foi processada anteriormente."), ephemeral=True)
            return

        await interaction.response.defer()

        membro = interaction.guild.get_member(ficha["membro_id"])
        if membro is None:
            try:
                membro = await interaction.guild.fetch_member(ficha["membro_id"])
            except discord.NotFound:
                membro = None

        ticket_channel = await _criar_ticket(
            interaction=interaction,
            area=self.area,
            config=self.config,
            staff_aprovador=interaction.user,
            membro=membro,
            respostas=ficha["respostas"],
        )

        try:
            await interaction.message.delete()
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass

        if membro is not None:
            info = AREA_INFO[self.area]
            try:
                await membro.send(embed=_aviso_embed(f"Sua ficha de **{info['rotulo']}** foi aceita! "
                    f"Um atendimento foi aberto em {ticket_channel.mention if ticket_channel else 'um canal/tópico dedicado'}."))
            except (discord.Forbidden, discord.HTTPException):
                pass

    @ui.button(label="Recusar", style=discord.ButtonStyle.danger, custom_id="ficha_recusar")
    async def recusar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        if not await self._checar_permissao(interaction):
            return

        ficha = FICHAS_PENDENTES.pop(interaction.message.id, None)
        if ficha is None:
            await interaction.response.send_message(embed=_aviso_embed("Esta ficha já foi processada anteriormente."), ephemeral=True)
            return

        await interaction.response.defer()

        info = AREA_INFO[self.area]
        data = _get_area_data(self.config, self.area)

        membro = interaction.guild.get_member(ficha["membro_id"])
        if membro is None:
            try:
                membro = await interaction.guild.fetch_member(ficha["membro_id"])
            except discord.NotFound:
                membro = None

        canal_logs_id = data.get("canal_logs_id")
        canal_logs = interaction.guild.get_channel(canal_logs_id) if canal_logs_id else None
        if canal_logs is not None:
            log_embed = discord.Embed(
                title=f"Ficha de {info['rotulo']} recusada",
                color=discord.Color.red(),
                description=(
                    f"**Recusado por:** {interaction.user.mention}\n"
                    f"**Membro:** {membro.mention if membro else ficha['membro_id']}"
                ),
            )
            log_embed.timestamp = _dt.datetime.now()
            try:
                await canal_logs.send(embed=log_embed)
            except (discord.Forbidden, discord.HTTPException):
                pass

        try:
            await interaction.message.delete()
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass

        if membro is not None:
            try:
                await membro.send(embed=_aviso_embed(f"Sua ficha de **{info['rotulo']}** foi recusada pela staff."))
            except (discord.Forbidden, discord.HTTPException):
                pass


# ---------------------------------------------------------------------------
# Criação e gestão do Ticket
# ---------------------------------------------------------------------------

def _build_ticket_embed(
    bot: discord.Client,
    area: str,
    ticket_data: dict,
    guild: discord.Guild | None = None,
) -> discord.Embed:
    info = AREA_INFO[area]
    bot_avatar = bot.user.display_avatar.url if bot.user else None

    assumido_por = ticket_data.get("assumido_por_id")
    status = "Migração sendo feita, aguarde um staff" if area == AREA_MIGRACAO else "Recrutamento sendo feito, aguarde um staff"
    if assumido_por:
        status = f"Em atendimento por <@{assumido_por}>"

    embed = discord.Embed(title=info["rotulo"], description=status, color=COR_PAINEL)
    embed.set_thumbnail(url=ticket_data.get("membro_avatar_url") or bot_avatar)

    embed.add_field(
        name="Quem assumiu:",
        value=f"<@{assumido_por}>" if assumido_por else "Ninguém assumiu ainda.",
        inline=False,
    )

    cargos_pendentes = ticket_data.get("cargos_pendentes") or []
    if cargos_pendentes:
        cargos_fmt = ", ".join(f"<@&{cid}>" for cid in cargos_pendentes)
    else:
        cargos_fmt = "Nenhum cargo."
    embed.add_field(name="Cargos:", value=cargos_fmt, inline=False)

    for pergunta, resposta in ticket_data.get("respostas", {}).items():
        embed.add_field(name=f"{pergunta}:", value=resposta or "N/A", inline=False)

    embed.add_field(name="Opção selecionada:", value=info["rotulo"], inline=False)

    embed.set_footer(text=guild.name if guild else "", icon_url=bot_avatar)
    embed.timestamp = _dt.datetime.now()
    return embed


def _build_log_embed(
    bot: discord.Client,
    area: str,
    fechado_por: discord.abc.User,
    membro: discord.Member | None,
    membro_id: int | None,
    assumido_por_id: int | None,
    cargos_entregues: list[discord.Role],
    participantes_extra: list[int],
    total_atendimentos: int,
    guild: discord.Guild | None = None,
) -> discord.Embed:
    info = AREA_INFO[area]
    bot_avatar = bot.user.display_avatar.url if bot.user else None

    embed = discord.Embed(title=f"{info['rotulo']} finalizada", color=COR_PAINEL)
    embed.set_author(name=f"{info['rotulo']} finalizada", icon_url=bot_avatar)

    if membro is not None:
        embed.set_thumbnail(url=membro.display_avatar.url)

    embed.add_field(name="Quem fechou:", value=fechado_por.mention, inline=False)

    if membro is not None:
        usuario_fmt = f"{membro.mention}\nTag: {membro}\nID: {membro.id}"
    elif membro_id is not None:
        usuario_fmt = f"ID: {membro_id}"
    else:
        usuario_fmt = "N/A"
    embed.add_field(name="Usuário(a):", value=usuario_fmt, inline=False)

    embed.add_field(
        name="Quem assumiu:",
        value=f"<@{assumido_por_id}>" if assumido_por_id else "Ninguém assumiu.",
        inline=False,
    )

    if cargos_entregues:
        cargos_fmt = ", ".join(role.mention for role in cargos_entregues)
    else:
        cargos_fmt = "Nenhum cargo entregue."
    embed.add_field(name="Cargos aplicados:", value=cargos_fmt, inline=False)

    membros_cargos_fmt = membro.mention if membro is not None and cargos_entregues else "N/A"
    embed.add_field(name="Membros que receberam cargos:", value=membros_cargos_fmt, inline=False)

    if participantes_extra:
        participantes_fmt = ", ".join(f"<@{pid}>" for pid in participantes_extra)
    else:
        participantes_fmt = "Nenhum."
    embed.add_field(name="Membros Adicionados ao Ticket:", value=participantes_fmt, inline=False)

    embed.add_field(name="Total de atendimentos:", value=f"`{total_atendimentos}`", inline=False)

    embed.set_footer(text=guild.name if guild else "", icon_url=bot_avatar)
    embed.timestamp = _dt.datetime.now()
    return embed


async def _criar_ticket(
    interaction: discord.Interaction,
    area: str,
    config: dict,
    staff_aprovador: discord.abc.User,
    membro: discord.Member | None,
    respostas: dict[str, str],
) -> discord.abc.GuildChannel | discord.Thread | None:
    data = _get_area_data(config, area)
    guild = interaction.guild
    modo = data.get("modo")

    nome_destino = membro.display_name if membro else "membro"
    nome_canal = f"{'mig' if area == AREA_MIGRACAO else 'rec'}-{nome_destino}".lower().replace(" ", "-")[:90]

    canal_logs_id = data.get("canal_logs_id")

    ticket_data = {
        "area": area,
        "membro_id": membro.id if membro else None,
        "membro_avatar_url": membro.display_avatar.url if membro else None,
        "membro_tag": str(membro) if membro else "Desconhecido",
        "staff_aprovador_id": staff_aprovador.id,
        "assumido_por_id": None,
        "cargos_pendentes": [],
        "respostas": respostas,
        "participantes_extra": [],
        "canal_logs_id": canal_logs_id,
        "config": config,
    }

    destino: discord.abc.GuildChannel | discord.Thread | None = None

    if modo == "topico":
        canal_base_id = data.get("topico_id")
        canal_base = guild.get_channel(canal_base_id) if canal_base_id else None
        if canal_base is None:
            await interaction.followup.send(embed=_aviso_embed("O canal base para criação de tópicos não foi encontrado. "
                "Avise a staff para reconfigurar."), ephemeral=True)
            return None
        try:
            thread = await canal_base.create_thread(
                name=nome_canal,
                type=discord.ChannelType.private_thread,
            )
            destino = thread
        except (discord.Forbidden, discord.HTTPException) as exc:
            await interaction.followup.send(embed=_aviso_embed(f"Erro ao criar tópico: `{exc}`"), ephemeral=True)
            return None

    elif modo == "categoria":
        categoria_id = data.get("categoria_id")
        categoria = guild.get_channel(categoria_id) if categoria_id else None
        if categoria is None:
            await interaction.followup.send(embed=_aviso_embed("A categoria configurada não foi encontrada. Avise a staff para reconfigurar."),
                ephemeral=True)
            return None
        try:
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
            }
            if membro is not None:
                overwrites[membro] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
            canal = await guild.create_text_channel(
                name=nome_canal,
                category=categoria,
                overwrites=overwrites,
            )
            destino = canal
        except (discord.Forbidden, discord.HTTPException) as exc:
            await interaction.followup.send(embed=_aviso_embed(f"Erro ao criar canal: `{exc}`"), ephemeral=True)
            return None

    else:
        await interaction.followup.send(embed=_aviso_embed("Nenhum modo (tópico/categoria) foi configurado para esta área. "
            "Avise a staff para configurar em **Usar tópico/canal**."), ephemeral=True)
        return None

    embed = _build_ticket_embed(interaction.client, area, ticket_data, guild)
    control_view = TicketControlView(area=area)

    mencoes = []
    if membro is not None:
        mencoes.append(membro.mention)
    for cargo_id in data.get("cargos_autorizados") or []:
        mencoes.append(f"<@&{cargo_id}>")

    try:
        ticket_msg = await destino.send(
            content=" ".join(mencoes) if mencoes else None,
            embed=embed,
            view=control_view,
        )
    except (discord.Forbidden, discord.HTTPException):
        ticket_msg = None

    ticket_data["mensagem_id"] = ticket_msg.id if ticket_msg else None
    TICKETS_ATIVOS[destino.id] = ticket_data

    return destino


async def _excluir_ticket_channel(channel: discord.abc.GuildChannel | discord.Thread) -> None:
    try:
        await channel.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass


# ---------------------------------------------------------------------------
# TicketControlView — botões Assumido / Painel Staff / Cancelar / Finalizar
# ---------------------------------------------------------------------------

class TicketControlView(ui.View):
    def __init__(self, area: str) -> None:
        super().__init__(timeout=None)
        self.area = area

    def _ticket_data(self, channel_id: int) -> dict | None:
        return TICKETS_ATIVOS.get(channel_id)

    def _tem_permissao(self, member: discord.Member, config: dict) -> bool:
        data = _get_area_data(config, self.area)
        cargos_autorizados = set(data.get("cargos_autorizados") or [])
        if not cargos_autorizados:
            return member.guild_permissions.manage_guild
        member_role_ids = {role.id for role in member.roles}
        return bool(cargos_autorizados & member_role_ids)

    async def _atualizar_embed(self, interaction: discord.Interaction, ticket_data: dict) -> None:
        embed = _build_ticket_embed(interaction.client, self.area, ticket_data, interaction.guild)
        try:
            await interaction.message.edit(embed=embed, view=self)
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass

    @ui.button(label="Assumido", style=discord.ButtonStyle.secondary, custom_id="ticket_assumido")
    async def assumido(self, interaction: discord.Interaction, button: ui.Button) -> None:
        ticket_data = self._ticket_data(interaction.channel.id)
        if ticket_data is None:
            await interaction.response.send_message(embed=_aviso_embed("Ticket não encontrado em memória."), ephemeral=True)
            return

        if not self._tem_permissao(interaction.user, ticket_data["config"]):
            await interaction.response.send_message(embed=_aviso_embed("Você não possui um cargo autorizado para assumir este atendimento."),
                ephemeral=True)
            return

        ticket_data["assumido_por_id"] = interaction.user.id
        await interaction.response.defer()
        await self._atualizar_embed(interaction, ticket_data)

    @ui.button(label="Painel Staff", style=discord.ButtonStyle.secondary, custom_id="ticket_painel_staff")
    async def painel_staff(self, interaction: discord.Interaction, button: ui.Button) -> None:
        ticket_data = self._ticket_data(interaction.channel.id)
        if ticket_data is None:
            await interaction.response.send_message(embed=_aviso_embed("Ticket não encontrado em memória."), ephemeral=True)
            return

        if not self._tem_permissao(interaction.user, ticket_data["config"]):
            await interaction.response.send_message(embed=_aviso_embed("Você não possui um cargo autorizado para usar o painel staff."),
                ephemeral=True)
            return

        view = TicketStaffPanelView(area=self.area, channel_id=interaction.channel.id)
        await interaction.response.send_message(embed=_aviso_embed("Selecione uma opção:"), view=view, ephemeral=True)

    @ui.button(label="Cancelar", style=discord.ButtonStyle.danger, custom_id="ticket_cancelar")
    async def cancelar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        ticket_data = self._ticket_data(interaction.channel.id)
        if ticket_data is None:
            await interaction.response.send_message(embed=_aviso_embed("Ticket não encontrado em memória."), ephemeral=True)
            return

        if not self._tem_permissao(interaction.user, ticket_data["config"]):
            await interaction.response.send_message(embed=_aviso_embed("Você não possui um cargo autorizado para cancelar este atendimento."),
                ephemeral=True)
            return

        await interaction.response.send_message(embed=_aviso_embed("Atendimento cancelado. Encerrando em instantes..."))
        TICKETS_ATIVOS.pop(interaction.channel.id, None)
        await _excluir_ticket_channel(interaction.channel)

    @ui.button(label="Finalizar", style=discord.ButtonStyle.success, custom_id="ticket_finalizar")
    async def finalizar(self, interaction: discord.Interaction, button: ui.Button) -> None:
        ticket_data = self._ticket_data(interaction.channel.id)
        if ticket_data is None:
            await interaction.response.send_message(embed=_aviso_embed("Ticket não encontrado em memória."), ephemeral=True)
            return

        if not self._tem_permissao(interaction.user, ticket_data["config"]):
            await interaction.response.send_message(embed=_aviso_embed("Você não possui um cargo autorizado para finalizar este atendimento."),
                ephemeral=True)
            return

        cargos_pendentes = ticket_data.get("cargos_pendentes") or []
        if not cargos_pendentes:
            await interaction.response.send_message(embed=_aviso_embed("Nenhum cargo foi atribuído ainda. Atribua ao menos 1 cargo "
                "em Painel Staff, Adicionar Cargos, antes de finalizar — "
                "do contrário o atendimento não é contabilizado."),
                ephemeral=True)
            return

        await interaction.response.defer()

        guild = interaction.guild
        config = ticket_data["config"]
        info = AREA_INFO[self.area]

        membro = guild.get_member(ticket_data["membro_id"]) if ticket_data.get("membro_id") else None
        if membro is None and ticket_data.get("membro_id"):
            try:
                membro = await guild.fetch_member(ticket_data["membro_id"])
            except discord.NotFound:
                membro = None

        cargos_entregues: list[discord.Role] = []
        if membro is not None:
            for cargo_id in cargos_pendentes:
                role = guild.get_role(cargo_id)
                if role is None:
                    continue
                try:
                    await membro.add_roles(role, reason=f"{info['rotulo']} finalizada por {interaction.user}")
                    cargos_entregues.append(role)
                except (discord.Forbidden, discord.HTTPException):
                    continue

        # Atualiza contador global do atendente
        secao_data = _get_section_config(config, SECTION, DEFAULTS)
        contador_key = info["contador_key"]
        secao_data[contador_key] = secao_data.get(contador_key, 0) + 1
        _set_section_config(config, SECTION, secao_data)
        total_atendimentos = secao_data[contador_key]

        # Log final
        canal_logs_id = ticket_data.get("canal_logs_id")
        canal_logs = guild.get_channel(canal_logs_id) if canal_logs_id else None
        if canal_logs is not None:
            log_embed = _build_log_embed(
                bot=interaction.client,
                area=self.area,
                fechado_por=interaction.user,
                membro=membro,
                membro_id=ticket_data.get("membro_id"),
                assumido_por_id=ticket_data.get("assumido_por_id"),
                cargos_entregues=cargos_entregues,
                participantes_extra=ticket_data.get("participantes_extra", []),
                total_atendimentos=total_atendimentos,
            )
            try:
                await canal_logs.send(embed=log_embed)
            except (discord.Forbidden, discord.HTTPException):
                pass

        if membro is not None:
            try:
                await membro.send(embed=_aviso_embed(f"Seu atendimento de {info['rotulo']} foi finalizado com sucesso."))
            except (discord.Forbidden, discord.HTTPException):
                pass

        # ----------------------------------------------------------------- #
        # INTEGRAÇÃO COM PONTUAÇÃO STAFF                                     #
        # Dispara o evento customizado para que o PontuacaoCog contabilize  #
        # o progresso/pontos do staff que executou o atendimento.           #
        #                                                                   #
        # Parâmetros do dispatch (mesma assinatura dos outros listeners):   #
        #   guild      — servidor onde ocorreu                              #
        #   ator       — membro da staff que finalizou o ticket             #
        #   membro_atendido — membro que recebeu o atendimento (pode ser   #
        #                     None se já saiu do servidor)                  #
        # ----------------------------------------------------------------- #
        evento = info.get("evento_concluido")
        if evento:
            interaction.client.dispatch(evento, guild, interaction.user, membro)

        TICKETS_ATIVOS.pop(interaction.channel.id, None)
        await _excluir_ticket_channel(interaction.channel)


# ---------------------------------------------------------------------------
# TicketStaffPanelView — dropdown interno do ticket
# ---------------------------------------------------------------------------

class TicketStaffPanelSelect(ui.Select):
    def __init__(self, area: str, channel_id: int) -> None:
        options = [
            discord.SelectOption(label="Notificar Membro", value="notificar", description="Enviar uma notificação ao membro"),
            discord.SelectOption(label="Adicionar Cargos", value="adicionar_cargos", description="Adicionar cargos de área aos membros do ticket"),
            discord.SelectOption(label="Adicionar Membro", value="adicionar_membro", description="Adicionar um membro ao ticket"),
            discord.SelectOption(label="Remover Membro", value="remover_membro", description="Remover um membro do ticket"),
            discord.SelectOption(label="Criar call", value="criar_call", description="Criar uma call para o ticket"),
        ]
        super().__init__(placeholder="Selecione uma opção", min_values=1, max_values=1, options=options)
        self.area = area
        self.channel_id = channel_id

    async def callback(self, interaction: discord.Interaction) -> None:
        ticket_data = TICKETS_ATIVOS.get(self.channel_id)
        if ticket_data is None:
            await interaction.response.send_message(embed=_aviso_embed("Ticket não encontrado em memória."), ephemeral=True)
            return

        escolha = self.values[0]

        if escolha == "notificar":
            membro_id = ticket_data.get("membro_id")
            if not membro_id:
                await interaction.response.send_message(embed=_aviso_embed("Nenhum membro associado a este ticket."), ephemeral=True)
                return
            info = AREA_INFO[self.area]
            membro = interaction.guild.get_member(membro_id)
            if membro is None:
                await interaction.response.send_message(embed=_aviso_embed("Membro não encontrado no servidor."), ephemeral=True)
                return
            try:
                await membro.send(embed=_aviso_embed(f"Você possui um atendimento de **{info['rotulo']}** em andamento. "
                    f"Acesse o canal/tópico do ticket para mais informações."))
                await interaction.response.send_message(embed=_aviso_embed(f"{membro.mention} foi notificado."), ephemeral=True)
            except (discord.Forbidden, discord.HTTPException):
                await interaction.response.send_message(embed=_aviso_embed("Não foi possível enviar a notificação (DMs fechadas)."), ephemeral=True)

        elif escolha == "adicionar_cargos":
            data = _get_area_data(ticket_data["config"], self.area)
            cargos_key = AREA_INFO[self.area]["cargos_key"]
            cargo_ids = data.get(cargos_key) or []
            if not cargo_ids:
                await interaction.response.send_message(embed=_aviso_embed("Nenhum cargo foi configurado para esta área ainda."), ephemeral=True)
                return
            view = AdicionarCargosView(guild=interaction.guild, area=self.area, channel_id=self.channel_id, cargo_ids=cargo_ids)
            await interaction.response.send_message(embed=_aviso_embed("Selecione os cargos que serão entregues ao finalizar:"), view=view, ephemeral=True)

        elif escolha == "adicionar_membro":
            view = AdicionarMembroView(channel_id=self.channel_id)
            await interaction.response.send_message(embed=_aviso_embed("Selecione o membro que será adicionado ao ticket:"), view=view, ephemeral=True)

        elif escolha == "remover_membro":
            view = RemoverMembroView(channel_id=self.channel_id)
            await interaction.response.send_message(embed=_aviso_embed("Selecione o membro que será removido do ticket:"), view=view, ephemeral=True)

        elif escolha == "criar_call":
            try:
                canal_voz = await interaction.guild.create_voice_channel(
                    name=f"call-{interaction.channel.name}"[:90],
                    category=interaction.channel.category if hasattr(interaction.channel, "category") else None,
                )
                await interaction.response.send_message(embed=_aviso_embed(f"Call criada: {canal_voz.mention}"), ephemeral=True)
            except (discord.Forbidden, discord.HTTPException) as exc:
                await interaction.response.send_message(embed=_aviso_embed(f"Erro ao criar call: `{exc}`"), ephemeral=True)


class TicketStaffPanelView(ui.View):
    def __init__(self, area: str, channel_id: int) -> None:
        super().__init__(timeout=180)
        self.add_item(TicketStaffPanelSelect(area, channel_id))


# ---------------------------------------------------------------------------
# Adicionar Cargos
# ---------------------------------------------------------------------------

class AdicionarCargosSelect(ui.Select):
    def __init__(self, guild: discord.Guild, area: str, channel_id: int, cargo_ids: list[int]) -> None:
        cargo_ids = cargo_ids[:25]
        self._cargo_ids = cargo_ids

        options = []
        for cid in cargo_ids:
            role = guild.get_role(cid)
            label = role.name if role else f"Cargo removido ({cid})"
            options.append(discord.SelectOption(label=label, value=str(cid)))

        super().__init__(
            placeholder="Selecione os cargos a entregar",
            min_values=0,
            max_values=len(cargo_ids) or 1,
            options=options,
        )
        self.area = area
        self.channel_id = channel_id

    async def callback(self, interaction: discord.Interaction) -> None:
        ticket_data = TICKETS_ATIVOS.get(self.channel_id)
        if ticket_data is None:
            await interaction.response.send_message(embed=_aviso_embed("Ticket não encontrado em memória."), ephemeral=True)
            return

        novos_ids = {int(v) for v in self.values}
        atuais = set(ticket_data.get("cargos_pendentes") or [])
        ticket_data["cargos_pendentes"] = list(atuais | novos_ids)

        guild = interaction.guild
        canal = guild.get_channel_or_thread(self.channel_id)
        if canal is not None and ticket_data.get("mensagem_id"):
            try:
                msg = await canal.fetch_message(ticket_data["mensagem_id"])
                embed = _build_ticket_embed(interaction.client, self.area, ticket_data, guild)
                await msg.edit(embed=embed)
            except (discord.Forbidden, discord.NotFound, discord.HTTPException):
                pass

        cargos_fmt = ", ".join(f"<@&{cid}>" for cid in ticket_data["cargos_pendentes"])
        await interaction.response.send_message(embed=_aviso_embed(f"Cargos acumulados para entrega: {cargos_fmt}"), ephemeral=True)


class AdicionarCargosView(ui.View):
    def __init__(self, guild: discord.Guild, area: str, channel_id: int, cargo_ids: list[int]) -> None:
        super().__init__(timeout=180)
        self.add_item(AdicionarCargosSelect(guild, area, channel_id, cargo_ids))


# ---------------------------------------------------------------------------
# Adicionar / Remover Membro
# ---------------------------------------------------------------------------

class AdicionarMembroSelect(ui.UserSelect):
    def __init__(self, channel_id: int) -> None:
        super().__init__(placeholder="Selecione o membro", min_values=1, max_values=1)
        self.channel_id = channel_id

    async def callback(self, interaction: discord.Interaction) -> None:
        membro = self.values[0]
        canal = interaction.guild.get_channel_or_thread(self.channel_id)
        if canal is None:
            await interaction.response.send_message(embed=_aviso_embed("Canal do ticket não encontrado."), ephemeral=True)
            return

        try:
            if isinstance(canal, discord.Thread):
                await canal.add_user(membro)
            else:
                await canal.set_permissions(membro, view_channel=True, send_messages=True)
        except (discord.Forbidden, discord.HTTPException) as exc:
            await interaction.response.send_message(embed=_aviso_embed(f"Erro ao adicionar membro: `{exc}`"), ephemeral=True)
            return

        ticket_data = TICKETS_ATIVOS.get(self.channel_id)
        if ticket_data is not None:
            ticket_data.setdefault("participantes_extra", [])
            if membro.id not in ticket_data["participantes_extra"]:
                ticket_data["participantes_extra"].append(membro.id)

        await interaction.response.send_message(embed=_aviso_embed(f"{membro.mention} adicionado ao ticket."), ephemeral=True)


class AdicionarMembroView(ui.View):
    def __init__(self, channel_id: int) -> None:
        super().__init__(timeout=180)
        self.add_item(AdicionarMembroSelect(channel_id))


class RemoverMembroSelect(ui.UserSelect):
    def __init__(self, channel_id: int) -> None:
        super().__init__(placeholder="Selecione o membro", min_values=1, max_values=1)
        self.channel_id = channel_id

    async def callback(self, interaction: discord.Interaction) -> None:
        membro = self.values[0]
        canal = interaction.guild.get_channel_or_thread(self.channel_id)
        if canal is None:
            await interaction.response.send_message(embed=_aviso_embed("Canal do ticket não encontrado."), ephemeral=True)
            return

        try:
            if isinstance(canal, discord.Thread):
                await canal.remove_user(membro)
            else:
                await canal.set_permissions(membro, overwrite=None)
        except (discord.Forbidden, discord.HTTPException) as exc:
            await interaction.response.send_message(embed=_aviso_embed(f"Erro ao remover membro: `{exc}`"), ephemeral=True)
            return

        ticket_data = TICKETS_ATIVOS.get(self.channel_id)
        if ticket_data is not None:
            participantes = ticket_data.get("participantes_extra") or []
            if membro.id in participantes:
                participantes.remove(membro.id)

        await interaction.response.send_message(embed=_aviso_embed(f"{membro.mention} removido do ticket."), ephemeral=True)


class RemoverMembroView(ui.View):
    def __init__(self, channel_id: int) -> None:
        super().__init__(timeout=180)
        self.add_item(RemoverMembroSelect(channel_id))