# OrionBot

OrionBot e uma base modular para um bot Discord em Python com `discord.py` 2.x.

O painel administrativo central e aberto por `!menu` e descobre automaticamente os modulos em `bot/exts/`. Qualquer arquivo `config_*.py` adicionado dentro de um modulo aparece no menu sem alterar codigo central.

## Principais recursos

- Prefixo dinamico por servidor, salvo em `bot.guild_config`.
- Comandos hibridos para funcionarem como slash commands e comandos por prefixo.
- Comando `/config prefix` para alterar o prefixo por servidor.
- Comando `/cor bot` para definir a cor padrao dos embeds do servidor.
- Menu central com `discord.ui.View`, `Select`, `Button` e `Modal`.
- Configuracoes persistidas em `data/guild_config.json`.
- Carregamento automatico de extensoes em `bot/exts/`.

## Como executar

1. Crie o ambiente:

```powershell
uv sync
```

2. Copie o exemplo de ambiente:

```powershell
Copy-Item .env.example .env
```

3. Preencha `DISCORD_TOKEN` no `.env`.

4. Execute:

```powershell
uv run python -m bot
```

Sem `uv`, tambem pode usar:

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -e .
.\.venv\Scripts\python -m bot
```

## Menu dinamico

O comando `!menu` escaneia `bot/exts/`. Cada pasta vira um modulo principal. Dentro de cada modulo, apenas arquivos `config_*.py` entram como submodulos configuraveis.

Todo `config_*.py` deve expor:

```python
MENU_INFO = {
    "name": "Warn",
    "emoji": "⚠️",
    "description": "Gerencie sistema de advertencias",
}

async def build_panel(guild, bot, config):
    ...

class ConfigView(discord.ui.View):
    ...
```

## Estrutura

- `bot/` - pacote principal.
- `bot/exts/` - modulos carregaveis do bot.
- `bot/exts/*/config_*.py` - paineis do menu central.
- `bot/utils/` - funcoes reutilizaveis.
- `data/` - configuracoes locais persistidas.
- `tests/` - testes automatizados.

mplementation Plan - Fix Navigation Buttons in Configuration Panels
Ensure that the navigation buttons ("Voltar" and "Inicio") consistently display, never duplicate, and function correctly across all configuration submodules under C:\Users\vivaldo\Documents\OrionBot\bot\exts.

User Review Required
NOTE

The fix is implemented as a centralized monkey patch in bot/exts/backend/menu.py on discord.ui.View.to_components. This avoids modifying 30+ submodule files individually, makes the layout row-calculation completely dynamic, and automatically replaces any broken custom back button callbacks with standard, working implementations.

Proposed Changes
Backend Component
[MODIFY] 
menu.py
Simplify ConfigSelect.callback line-type and class checking to use string checking to avoid dynamic reload namespace mismatches.
Add a monkey patch to discord.ui.View.to_components at the end of the file.
The monkey patch will run when any configuration view (named ConfigView or SubmoduleConfigView) is rendered to be sent to Discord.
It will:
Identify any existing back/home buttons (standard or custom).
Discard them from the children list while preserving their intended row.
Determine item weights and counts per row to find the best row for the navigation buttons, preventing crashes from exceeding 5 items per row.
Instantiate standard, fully-functional BackToModuleButton and HomeButton in the determined row.
Cleanly append them to the children list.
Verification Plan
Manual Verification
Start the bot on a local server.
Open the central config menu (!menu).
Choose various submodules under Segurança (filtering) and Servidor (help_channels).
Verify that both "Voltar" and "Inicio" buttons are present, positioned neatly, and never duplicate.
Interact with submodule buttons (e.g., click Ativar/Desativar) to confirm that the views update and that the navigation buttons persist.
Click "Voltar" and "Inicio" to verify they successfully navigate back to the module menu and main menu respectively.