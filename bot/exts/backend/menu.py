from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from bot import constants
from bot.bot import OrionBot
from bot.embed import make_embed

# ╔══════════════════════════════════════════════════════════════╗
# ║                     CONSTANTES DO EMBED                      ║
# ║   Substitui os valores abaixo pelas tuas ligações reais.     ║
# ╚══════════════════════════════════════════════════════════════╝
WHITE_COLOR  = 0xFFFFFF
SUPPORT_URL  = "https://discord.gg/SEU_LINK"
SITE_URL     = "https://seusite.com"
BANNER_URL   = "https://i.imgur.com/ToHCJfE.webp"

# ╔══════════════════════════════════════════════════════════════╗
# ║              NOMES DE EXIBIÇÃO DOS MÓDULOS                   ║
# ╔══════════════════════════════════════════════════════════════╝
MODULE_DISPLAY_NAMES: dict[str, str] = {
    "aparencia":     "Aparencia",
    "backend":       "Backend",
    "filtering":     "Segurança",
    "fun":           "Diversao",
    "help_channels": "Servidor",
    "help-channels": "Canais de Ajuda",
    "info":          "Informacoes",
    "moderation":    "Moderacao",
    "recruitment":   "Recrutamento",
    "supervision":   "Monitoramento",
    "utils":         "Ferramentas",
    "welcome":       "Boas Vindas",
    "economy":       "Economia",
    "leveling":      "Niveis",
    "music":         "Musica",
    "tickets":       "Tickets",
    "autorole":      "Autorole",
    "logging":       "Registos",
    "giveaway":      "Sorteios",
    "starboard":     "Destaques",
    "security":      "Seguranca",
}

# ╔══════════════════════════════════════════════════════════════╗
# ║                  EMOJIS DOS MÓDULOS (OPCIONAL)               ║
# ║  Se o módulo não estiver aqui, ele ficará sem emoji no menu. ║
# ╚══════════════════════════════════════════════════════════════╝
MODULE_EMOJIS: dict[str, str] = {
    "help_channels": "<:14551staff:1513659639277944985>",
    # Você pode adicionar outros abaixo depois, como por exemplo:
    # "economy": "💰",
    # "music": "🎵",
    # "tickets": "🎫",
}

# ╔══════════════════════════════════════════════════════════════╗
# ║              DESCRIÇÕES DO DROPDOWN DE MÓDULOS               ║
# ║      (Mantido apenas para aparecer na lista de escolha)      ║
# ╚══════════════════════════════════════════════════════════════╝
MODULE_DESCRIPTIONS: dict[str, str] = {
    "aparencia":     "Avatar, nome, banner, prefixo e cor do bot",
    "backend":       "Base de dados, cache, tokens e integracoes internas",
    "filtering":     "Proteção completa para o seu servidor",
    "fun":           "Jogos, memes, enquetes e comandos de entretenimento",
    "help_channels": "Sistemas Diversos para o seu servidor",
    "help-channels": "Sistemas Diversos para o seu servidor",
    "info":          "Informacoes do servidor, membros e estatisticas",
    "moderation":    "Punicoes, logs, automod e regras do servidor",
    "recruitment":   "Vagas, candidaturas e recrutamento de membros",
    "supervision":   "Monitorizacao, alertas e auditoria do servidor",
    "utils":         "Utilitarios gerais, lembretes e ferramentas extras",
    "welcome":       "Mensagem de boas-vindas, saida e configuracao de cargos",
    "economy":       "Moeda, loja, inventario e sistema de economia",
    "leveling":      "XP, niveis, ranking e recompensas por activity",
    "music":         "Player de musica, filas e configuracoes de audio",
    "tickets":       "Sistema de tickets, categorias e atendimento",
    "autorole":      "Cargos automaticos ao entrar, reacoes e boosters",
    "logging":       "Logs de acoes, canais de auditoria e registros",
    "giveaway":      "Sorteios, premios e gestao de eventos do servidor",
    "starboard":     "Canal de destaques e configuracao de estrelas",
    "security":      "Protecao completa e antivirus para o servidor",
}

# ╔══════════════════════════════════════════════════════════════╗
# ║                CONTEÚDO DO EMBED POR MÓDULO                  ║
# ║      Removidos os textos longos para limpar o visual         ║
# ╚══════════════════════════════════════════════════════════════╝
MODULE_EMBED_CONTENT: dict[str, tuple[str, str]] = {
    "aparencia":    ("Painel de Gestao e Identidade Visual", ""),
    "filtering":    ("Painel de Filtragem e Moderacao de Conteudo", ""),
    "moderation":   ("Painel de Moderacao e Disciplina", ""),
    "welcome":      ("Painel de Boas-Vindas e Saida de Membros", ""),
    "autorole":     ("Painel de Cargos Automaticos", ""),
    "leveling":     ("Painel de Niveis e Progressao", ""),
    "economy":      ("Painel de Economia e Loja", ""),
    "music":        ("Painel de Musica e Audio", ""),
    "tickets":      ("Painel de Tickets e Atendimento", ""),
    "logging":      ("Painel de Registos e Auditoria", ""),
    "info":         ("Painel de Informacoes e Estatisticas", ""),
    "giveaway":     ("Painel de Gestao do Servidor", ""),
    "starboard":    ("Painel de Destaques e Starboard", ""),
    "recruitment":  ("Painel de Recrutamento e Candidaturas", ""),
    "supervision":  ("Painel de Monitoramento e Supervision", ""),
    "utils":        ("Painel de Utilitarios e Ferramentas", ""),
    "security":     ("Painel de Seguranca e Protecao", ""),
    "backend":      ("Painel de Backend e Integracoes", ""),
    "fun":          ("Painel de Entretenimento e Diversao", ""),
    "help_channels":("Painel de diversos para o servidor", ""),
    "help-channels":("Painel de Configuração de Sistemas Diversos", ""),
}

# ╔══════════════════════════════════════════════════════════════╗
# ║                     FUNÇÕES AUXILIARES                       ║
# ╚══════════════════════════════════════════════════════════════╝

_SUBMODULE_SEPARATOR = "|"

@dataclass(slots=True)
class ModuleInfo:
    slug: str
    name: str
    path: Path
    config_count: int
    emoji: str | None = None

@dataclass(slots=True)
class ConfigInfo:
    module_slug: str
    file_stem: str
    import_path: str
    name: str
    emoji: str | None
    description: str

def humanize(value: str) -> str:
    return value.replace("_", " ").replace("-", " ").title()

def is_visible_dir(path: Path) -> bool:
    return (
        path.is_dir()
        and path.name not in constants.IGNORED_MENU_NAMES
        and not path.name.startswith(("_", "."))
    )

def discover_modules() -> list[ModuleInfo]:
    modules: list[ModuleInfo] = []
    for path in sorted(constants.EXTENSIONS_PATH.iterdir()):
        if not is_visible_dir(path):
            continue
        config_count = len(list(path.glob("config_*.py")))
        if config_count == 0:
            continue
            
        display_name = MODULE_DISPLAY_NAMES.get(path.name.lower()) or humanize(path.name)
        emoji_str = MODULE_EMOJIS.get(path.name.lower())
        
        modules.append(ModuleInfo(path.name, display_name, path, config_count, emoji_str))
    return modules

def discover_config_panels(module_slug: str) -> list[ConfigInfo]:
    module_path = constants.EXTENSIONS_PATH / module_slug
    panels: list[ConfigInfo] = []
    if not is_visible_dir(module_path):
        return panels

    for file in sorted(module_path.glob("config_*.py")):
        if file.name.startswith(("_", ".")):
            continue
        import_path = f"bot.exts.{module_slug}.{file.stem}"
        mod = importlib.import_module(import_path)
        info = getattr(mod, "MENU_INFO", {})

        if isinstance(info, list):
            for item in info:
                name = str(item.get("name") or humanize(file.stem.removeprefix("config_")))
                emoji = item.get("emoji") or None
                description = str(item.get("description") or f"Configurar {name}")
                submodule_slug = item.get("slug", "")
                encoded_value = (
                    f"{import_path}{_SUBMODULE_SEPARATOR}{submodule_slug}"
                    if submodule_slug
                    else import_path
                )
                panels.append(
                    ConfigInfo(
                        module_slug=module_slug,
                        file_stem=file.stem,
                        import_path=encoded_value,
                        name=name,
                        emoji=str(emoji) if emoji else None,
                        description=description[:100],
                    )
                )
        else:
            name = str(info.get("name") or humanize(file.stem.removeprefix("config_")))
            emoji = info.get("emoji") or None
            description = str(info.get("description") or f"Configurar {name}")
            panels.append(
                ConfigInfo(
                    module_slug=module_slug,
                    file_stem=file.stem,
                    import_path=import_path,
                    name=name,
                    emoji=str(emoji) if emoji else None,
                    description=description[:100],
                )
            )
    return panels

def get_module_description(module: ModuleInfo) -> str:
    desc = MODULE_DESCRIPTIONS.get(module.slug.lower())
    if desc:
        return desc[:100]
    return f"Configurar {module.name} ({module.config_count} painel(is))"[:100]

# ╔══════════════════════════════════════════════════════════════╗
# ║                        VIEWS E BOTÕES                        ║
# ╚══════════════════════════════════════════════════════════════╝

class OwnerBoundView(discord.ui.View):
    def __init__(self, bot: OrionBot, owner_id: int, *, timeout: float | None = 300) -> None:
        super().__init__(timeout=timeout)
        self.bot = bot
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message(
            "Este painel pertence a outro administrador.", ephemeral=True
        )
        return False

class HomeButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Inicio", style=discord.ButtonStyle.secondary)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        view = MainMenuView(self.view.bot, self.view.owner_id)
        embed = build_home_embed(self.view.bot, interaction.guild, interaction.user)
        await interaction.edit_original_response(embed=embed, view=view)

class BackToModulesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.secondary)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        view = MainMenuView(self.view.bot, self.view.owner_id)
        embed = build_home_embed(self.view.bot, interaction.guild, interaction.user)
        await interaction.edit_original_response(embed=embed, view=view)

class BackToModuleButton(discord.ui.Button):
    def __init__(self, module_slug: str) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.secondary)
        self.module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        view = ModuleMenuView(self.view.bot, self.view.owner_id, self.module_slug)
        embed = build_module_embed(self.view.bot, interaction.guild, self.module_slug, interaction.user)
        await interaction.edit_original_response(embed=embed, view=view)

# ╔══════════════════════════════════════════════════════════════╗
# ║                             SELECTS                          ║
# ╚══════════════════════════════════════════════════════════════╝

class ModuleSelect(discord.ui.Select):
    def __init__(self) -> None:
        modules = discover_modules()
        options = [
            discord.SelectOption(
                label=module.name,
                value=module.slug,
                description=get_module_description(module),
                emoji=module.emoji,
            )
            for module in modules
        ]
        if not options:
            options = [
                discord.SelectOption(
                    label="Nenhum modulo configuravel",
                    value="__none__",
                    description="Crie arquivos config_*.py dentro de bot/exts.",
                )
            ]
        super().__init__(placeholder="Escolha um modulo", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        module_slug = self.values[0]
        if module_slug == "__none__":
            await interaction.response.defer()
            return
        await interaction.response.defer()
        view = ModuleMenuView(self.view.bot, self.view.owner_id, module_slug)
        embed = build_module_embed(self.view.bot, interaction.guild, module_slug, interaction.user)
        await interaction.edit_original_response(embed=embed, view=view)

class ConfigSelect(discord.ui.Select):
    def __init__(self, module_slug: str) -> None:
        self.module_slug = module_slug
        panels = discover_config_panels(module_slug)
        options = [
            discord.SelectOption(
                label=panel.name,
                value=panel.import_path,
                description=panel.description,
                emoji=panel.emoji,
            )
            for panel in panels
        ]
        if not options:
            options = [
                discord.SelectOption(
                    label="Nenhum painel",
                    value="__none__",
                    description="Este modulo ainda nao possui config_*.py.",
                )
            ]
        super().__init__(placeholder="Escolha um painel de configuracao", options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        raw_value = self.values[0]

        if raw_value == "__none__":
            await interaction.response.defer()
            return

        if interaction.guild is None:
            await interaction.response.send_message(
                "Este painel so funciona em servidores.", ephemeral=True
            )
            return

        await interaction.response.defer()

        if _SUBMODULE_SEPARATOR in raw_value:
            _parent_import_path, submodule_slug = raw_value.split(_SUBMODULE_SEPARATOR, 1)
        else:
            _parent_import_path = raw_value
            submodule_slug = None

        config = self.view.bot.get_guild_config(interaction.guild.id)

        if submodule_slug:
            submodule_import_path = f"bot.exts.{self.module_slug}.{submodule_slug}"
            sub_mod = importlib.import_module(submodule_import_path)
            panel_result = await sub_mod.build_panel(interaction.guild, self.view.bot, config)
            if isinstance(panel_result, tuple):
                embed, view = panel_result
                view.owner_id = interaction.user.id
            else:
                embed = panel_result
                view = sub_mod.ConfigView(self.view.bot, self.view.owner_id, self.module_slug)
        else:
            mod = importlib.import_module(_parent_import_path)
            panel_result = await mod.build_panel(interaction.guild, self.view.bot, config)
            if isinstance(panel_result, tuple):
                embed, view = panel_result
                view.owner_id = interaction.user.id
            else:
                embed = panel_result
                view = mod.ConfigView(self.view.bot, self.view.owner_id, self.module_slug)

        from bot.utils.panels import SectionConfigView as _SCV
        if not isinstance(view, _SCV):
            if not any(isinstance(child, BackToModuleButton) for child in view.children):
                view.add_item(BackToModuleButton(self.module_slug))
            if not any(isinstance(child, HomeButton) for child in view.children):
                view.add_item(HomeButton())

        await interaction.edit_original_response(embed=embed, view=view)

# ╔══════════════════════════════════════════════════════════════╗
# ║                      VIEWS COMPOSTAS                         ║
# ╚══════════════════════════════════════════════════════════════╝

class MainMenuView(OwnerBoundView):
    def __init__(self, bot: OrionBot, owner_id: int) -> None:
        super().__init__(bot, owner_id)
        self.add_item(ModuleSelect())

class ModuleMenuView(OwnerBoundView):
    def __init__(self, bot: OrionBot, owner_id: int, module_slug: str) -> None:
        super().__init__(bot, owner_id)
        self.module_slug = module_slug
        self.add_item(ConfigSelect(module_slug))
        self.add_item(BackToModulesButton())
        self.add_item(HomeButton())

class ConfigPanelView(OwnerBoundView):
    def __init__(self, bot: OrionBot, owner_id: int, module_slug: str) -> None:
        super().__init__(bot, owner_id)
        self.module_slug = module_slug

# ╔══════════════════════════════════════════════════════════════╗
# ║                   CONSTRUTORES DE EMBED                      ║
# ╚══════════════════════════════════════════════════════════════╝

def build_home_embed(
    bot: OrionBot,
    guild: discord.Guild | None,
    member: discord.Member | discord.User | None = None,
) -> discord.Embed:
    icon    = guild.icon.url if guild and guild.icon else None
    display = member.display_name if member else "Administrador"

    e = discord.Embed(
        title=f"Central de Configuracoes — {display}",
        description=(
            f"Ola, **{display}**. "
            "Seja bem-vindo a central de configuracoes do bot.\n\n"
            f"[Meu Site]({SITE_URL})  •  [Suporte]({SUPPORT_URL})"
        ),
        color=WHITE_COLOR,
        timestamp=discord.utils.utcnow(),
    )

    avatar_config = None
    if guild is not None:
        appearance = bot.get_config_section(guild.id, "appearance")
        if appearance:
            avatar_config = appearance.get("avatar_url")
            
    if avatar_config:
        e.set_thumbnail(url=avatar_config)
    elif bot.user and bot.user.display_avatar:
        e.set_thumbnail(url=bot.user.display_avatar.url)

    e.set_image(url=BANNER_URL)
    e.set_footer(text=guild.name if guild else "Bot", icon_url=icon)
    return e


def build_module_embed(
    bot: OrionBot,
    guild: discord.Guild | None,
    module_slug: str,
    member: discord.Member | discord.User | None = None,
) -> discord.Embed:
    icon    = guild.icon.url if guild and guild.icon else None
    display = member.display_name if member else "Administrador"

    content = MODULE_EMBED_CONTENT.get(module_slug.lower())
    if content:
        titulo, descricao = content
    else:
        titulo    = f"Painel de {humanize(module_slug)}"
        descricao = ""

    embed = discord.Embed(
        title=f"Ola, {display} — {titulo}",
        description=descricao, 
        color=WHITE_COLOR,
        timestamp=discord.utils.utcnow(),
    )

    avatar_config = None
    if guild is not None:
        appearance = bot.get_config_section(guild.id, "appearance")
        if appearance:
            avatar_config = appearance.get("avatar_url")
            
    if avatar_config:
        embed.set_thumbnail(url=avatar_config)
    elif bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    if BANNER_URL:
        embed.set_image(url=BANNER_URL)

    embed.set_footer(text=guild.name if guild else "Servidor", icon_url=icon)
    return embed

# ╔══════════════════════════════════════════════════════════════╗
# ║                              COG                             ║
# ╚══════════════════════════════════════════════════════════════╝

class CentralMenu(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.hybrid_command(name="menu", description="Abre o painel central de configuracoes.")
    @app_commands.default_permissions(manage_guild=True)
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def menu(self, ctx: commands.Context[OrionBot]) -> None:
        embed = build_home_embed(self.bot, ctx.guild, ctx.author)
        view  = MainMenuView(self.bot, ctx.author.id)
        await ctx.send(embed=embed, view=view)


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(CentralMenu(bot))