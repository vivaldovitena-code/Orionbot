import os

for pasta, _, arquivos in os.walk("bot"):
    for nome in arquivos:
        if nome.endswith(".py"):
            caminho = os.path.join(pasta, nome)
            try:
                with open(caminho, "r", encoding="utf-8") as f:
                    for i, linha in enumerate(f, 1):
                        if 'name="ban"' in linha:
                            print(f"{caminho}:{i}: {linha.strip()}")
            except Exception as e:
                print(f"Erro lendo {caminho}: {e}")