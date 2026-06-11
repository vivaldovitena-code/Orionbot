# Menu Dinamico

O menu central fica em `bot/exts/backend/menu.py`.

Adicionar um painel novo exige apenas:

1. Criar uma pasta em `bot/exts/` se o modulo ainda nao existir.
2. Criar um arquivo `config_nome.py`.
3. Definir `MENU_INFO`, `build_panel()` e `ConfigView`.

O import e feito por `importlib` usando o caminho `bot.exts.<modulo>.<config>`.
