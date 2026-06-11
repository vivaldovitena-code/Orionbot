from __future__ import annotations

import os
import re

async def main() -> None:
    print("Iniciando a geracao de submodulos para o modulo Servidor...")

    submodules = [
        {
            "slug": "config_help_autocargo",
            "name": "Auto Cargo",
            "desc": "Atribuicao automatica de cargos quando novos membros entram.",
            "defaults": {
                "enabled": False,
                "role_id": None
            },
            "prompt": "Informe o cargo (mencao ou ID) para auto-atribuicao! Escreva resetar para limpar.",
            "listener": """
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if not cfg.get("enabled", False):
            return
        role_id = cfg.get("role_id")
        if not role_id:
            return
        role = member.guild.get_role(role_id)
        if role:
            try:
                await member.add_roles(role, reason="Auto Cargo")
            except Exception:
                pass
"""
        },
        {
            "slug": "config_help_autoreactions",
            "name": "Auto Reacoes",
            "desc": "Adicao automatica de reacoes a mensagens enviadas em canais especificos.",
            "defaults": {
                "enabled": False,
                "channel_id": None,
                "emojis": []
            },
            "prompt": "Informe o canal (mencao ou ID) e os emojis a serem adicionados! Exemplo: #memes thumbsup thumbsdown (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        channel_id = cfg.get("channel_id")
        if not channel_id or message.channel.id != channel_id:
            return
        emojis = cfg.get("emojis", [])
        for em in emojis:
            try:
                await message.add_reaction(em)
            except Exception:
                pass
"""
        },
        {
            "slug": "config_help_userreactions",
            "name": "Reacoes por Usuarios",
            "desc": "Adicao automatica de reacoes a mensagens enviadas por utilizadores especificos.",
            "defaults": {
                "enabled": False,
                "user_id": None,
                "emojis": []
            },
            "prompt": "Informe o usuario (mencao ou ID) e os emojis a serem adicionados! Exemplo: @Usuario smile heart (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        user_id = cfg.get("user_id")
        if not user_id or message.author.id != user_id:
            return
        emojis = cfg.get("emojis", [])
        for em in emojis:
            try:
                await message.add_reaction(em)
            except Exception:
                pass
"""
        },
        {
            "slug": "config_help_automsg",
            "name": "Auto Mensagem",
            "desc": "Envio automatico de mensagens periodicas num canal especifico.",
            "defaults": {
                "enabled": False,
                "channel_id": None,
                "message": ""
            },
            "prompt": "Informe o canal (mencao ou ID) e a mensagem automatica! Exemplo: #anuncios Lembre-se de ler as regras! (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        if message.content.startswith("!automsg"):
            channel_id = cfg.get("channel_id")
            msg_content = cfg.get("message")
            if channel_id and msg_content:
                channel = message.guild.get_channel(channel_id)
                if channel:
                    await channel.send(msg_content)
"""
        },
        {
            "slug": "config_help_autoresponse",
            "name": "Auto Resposta",
            "desc": "Resposta automatica a mensagens que contem palavras-chave configuradas.",
            "defaults": {
                "enabled": False,
                "trigger": "",
                "response": ""
            },
            "prompt": "Informe a palavra-chave e a resposta automatica! Exemplo: ajuda Caso precise de ajuda abra um ticket. (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        trigger = cfg.get("trigger", "").lower()
        response = cfg.get("response", "")
        if trigger and response and trigger in message.content.lower():
            try:
                await message.reply(response)
            except Exception:
                pass
"""
        },
        {
            "slug": "config_help_hidecalls",
            "name": "Esconder Calls",
            "desc": "Oculta automaticamente canais de voz vazios configurados.",
            "defaults": {
                "enabled": False,
                "channels_to_hide": []
            },
            "prompt": "Informe o canal de voz (ID ou mencao) a ser ocultado quando vazio! (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if not cfg.get("enabled", False):
            return
        channels_to_hide = cfg.get("channels_to_hide", [])
        
        if before.channel and before.channel.id in channels_to_hide:
            if len(before.channel.members) == 0:
                try:
                    overwrite = before.channel.overwrites_for(member.guild.default_role)
                    overwrite.view_channel = False
                    await before.channel.set_permissions(member.guild.default_role, overwrite=overwrite, reason="Esconder Call vazia")
                except Exception:
                    pass
        if after.channel and after.channel.id in channels_to_hide:
            try:
                overwrite = after.channel.overwrites_for(member.guild.default_role)
                overwrite.view_channel = True
                await after.channel.set_permissions(member.guild.default_role, overwrite=overwrite, reason="Mostrar Call ocupada")
            except Exception:
                pass
"""
        },
        {
            "slug": "config_help_welcome",
            "name": "Bem Vindo",
            "desc": "Envia mensagens personalizadas de boas-vindas para novos membros.",
            "defaults": {
                "enabled": False,
                "channel_id": None,
                "message": "Seja muito bem-vindo ao servidor!"
            },
            "prompt": "Informe o canal (mencao ou ID) e a mensagem de boas-vindas! (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if not cfg.get("enabled", False):
            return
        channel_id = cfg.get("channel_id")
        if not channel_id:
            return
        channel = member.guild.get_channel(channel_id)
        if channel:
            msg = cfg.get("message", "Seja bem-vindo!")
            msg = msg.replace("{member}", member.mention).replace("{guild}", member.guild.name)
            try:
                await channel.send(msg)
            except Exception:
                pass
"""
        },
        {
            "slug": "config_help_clockin",
            "name": "Bate Ponto",
            "desc": "Gerenciamento e registro de bate ponto de staff ou moderadores.",
            "defaults": {
                "enabled": False,
                "log_channel_id": None,
                "staff_role_id": None
            },
            "prompt": "Informe o canal de logs e o cargo de Staff! Exemplo: #ponto-logs @Staff (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        if message.content.strip().lower() == "!ponto":
            staff_role_id = cfg.get("staff_role_id")
            if staff_role_id:
                role = message.guild.get_role(staff_role_id)
                if role not in message.author.roles:
                    await message.reply("Apenas a equipe Staff pode usar este comando.")
                    return
            log_channel_id = cfg.get("log_channel_id")
            if log_channel_id:
                log_ch = message.guild.get_channel(log_channel_id)
                if log_ch:
                    await log_ch.send(f"Bate Ponto: {message.author.mention} registrou presenca as {time.strftime('%H:%M:%S')}.")
                    await message.reply("Presenca registrada com sucesso!")
"""
        },
        {
            "slug": "config_help_automute",
            "name": "Desmute Automatico",
            "desc": "Desmuta automaticamente utilizadores apos o fim da punicao.",
            "defaults": {
                "enabled": False,
                "mute_role_id": None
            },
            "prompt": "Informe o cargo de Muted (ID ou mencao) para desmute automatico! (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        cfg = _cfg(self.bot, after.guild.id)
        if not cfg.get("enabled", False):
            return
        mute_role_id = cfg.get("mute_role_id")
        if not mute_role_id:
            return
        role = after.guild.get_role(mute_role_id)
        if role and role in after.roles and role not in before.roles:
            async def auto_unmute():
                await asyncio.sleep(600)
                try:
                    await after.remove_roles(role, reason="Tempo de mute expirado (Auto)")
                except Exception:
                    pass
            asyncio.create_task(auto_unmute())
"""
        },
        {
            "slug": "config_help_mention",
            "name": "Mencao",
            "desc": "Alerta a administracao caso cargos importantes sejam mencionados.",
            "defaults": {
                "enabled": False,
                "roles_to_monitor": [],
                "alert_channel_id": None
            },
            "prompt": "Informe o canal de alertas e os cargos a monitorar! Exemplo: #alertas @Staff @Mod (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        roles_to_monitor = cfg.get("roles_to_monitor", [])
        alert_channel_id = cfg.get("alert_channel_id")
        if not alert_channel_id or not roles_to_monitor:
            return
        
        mentioned_roles = [r.id for r in message.role_mentions if r.id in roles_to_monitor]
        if mentioned_roles:
            alert_ch = message.guild.get_channel(alert_channel_id)
            if alert_ch:
                await alert_ch.send(
                    f"Alerta: O cargo de moderacao foi mencionado por {message.author.mention} no canal {message.channel.mention}."
                )
"""
        },
        {
            "slug": "config_help_availablebots",
            "name": "Bots Disponiveis",
            "desc": "Mantem controle da disponibilidade online de bots publicos essenciais.",
            "defaults": {
                "enabled": False,
                "bots_to_monitor": [],
                "log_channel_id": None
            },
            "prompt": "Informe o canal de logs e os IDs dos bots a monitorar! Exemplo: #logs 123456789012345678 (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_presence_update(self, before: discord.Member, after: discord.Member) -> None:
        if not after.bot:
            return
        cfg = _cfg(self.bot, after.guild.id)
        if not cfg.get("enabled", False):
            return
        bots_to_monitor = cfg.get("bots_to_monitor", [])
        if after.id not in bots_to_monitor:
            return
        if before.status != after.status and after.status == discord.Status.offline:
            log_channel_id = cfg.get("log_channel_id")
            if log_channel_id:
                log_ch = after.guild.get_channel(log_channel_id)
                if log_ch:
                    await log_ch.send(f"Alerta: O bot {after.name} ({after.id}) ficou offline!")
"""
        },
        {
            "slug": "config_help_tempcall",
            "name": "Call Temporaria",
            "desc": "Cria canais de voz temporarios automaticamente quando um membro entra no canal hub.",
            "defaults": {
                "enabled": False,
                "hub_channel_id": None,
                "category_id": None
            },
            "prompt": "Informe o canal Hub (Voz) e a Categoria! Exemplo: 1234567890 9876543210 (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if not cfg.get("enabled", False):
            return
        hub_channel_id = cfg.get("hub_channel_id")
        if not hub_channel_id:
            return
        
        if after.channel and after.channel.id == hub_channel_id:
            category_id = cfg.get("category_id")
            category = member.guild.get_channel(category_id) if category_id else None
            try:
                temp_ch = await member.guild.create_voice_channel(
                    name=f"Call de {member.name}",
                    category=category,
                    reason="Call Temporaria"
                )
                await member.move_to(temp_ch)
            except Exception:
                pass
        
        if before.channel and before.channel.id != hub_channel_id and before.channel.name.startswith("Call de "):
            if len(before.channel.members) == 0:
                try:
                    await before.channel.delete(reason="Call temporaria vazia")
                except Exception:
                    pass
"""
        },
        {
            "slug": "config_help_organizecall",
            "name": "Organizar Call",
            "desc": "Organiza e move utilizadores de voz de forma dinamica.",
            "defaults": {
                "enabled": False
            },
            "prompt": "Nenhuma configuracao extra. Ative para permitir comandos de organizacao de voz.",
            "listener": """
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        if message.content.startswith("!organizar"):
            await message.reply("Organizar Call ativa. Use as ferramentas de painel para gerir.")
"""
        },
        {
            "slug": "config_help_callcounter",
            "name": "Contador em Call",
            "desc": "Mostra o total de membros conectados em chamadas de voz no nome de um canal.",
            "defaults": {
                "enabled": False,
                "channel_id": None
            },
            "prompt": "Informe o canal do contador (Voz/Texto ID)! Exemplo: 123456789 (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if not cfg.get("enabled", False):
            return
        channel_id = cfg.get("channel_id")
        if not channel_id:
            return
        channel = member.guild.get_channel(channel_id)
        if channel:
            in_call = sum(len(c.members) for c in member.guild.voice_channels)
            try:
                await channel.edit(name=f"Em Call: {in_call}")
            except Exception:
                pass
"""
        },
        {
            "slug": "config_help_membercounter",
            "name": "Contador de Membros",
            "desc": "Exibe o numero total de membros do servidor no nome de um canal.",
            "defaults": {
                "enabled": False,
                "channel_id": None
            },
            "prompt": "Informe o canal do contador (Voz/Texto ID)! Exemplo: 123456789 (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if not cfg.get("enabled", False):
            return
        channel_id = cfg.get("channel_id")
        if not channel_id:
            return
        channel = member.guild.get_channel(channel_id)
        if channel:
            total = member.guild.member_count
            try:
                await channel.edit(name=f"Membros: {total}")
            except Exception:
                pass
"""
        },
        {
            "slug": "config_help_channelopen",
            "name": "Abertura de Canal",
            "desc": "Abre ou fecha canais automaticamente em horarios programados.",
            "defaults": {
                "enabled": False,
                "channels_config": {}
            },
            "prompt": "Informe o canal e o status! Exemplo: #chat open (ou close). (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        if message.content.startswith("!abrir"):
            try:
                overwrite = message.channel.overwrites_for(message.guild.default_role)
                overwrite.send_messages = True
                await message.channel.set_permissions(message.guild.default_role, overwrite=overwrite)
                await message.reply("Canal aberto com sucesso!")
            except Exception:
                pass
"""
        },
        {
            "slug": "config_help_form",
            "name": "Formulario",
            "desc": "Cria formularios e questionarios de inscricao para utilizadores.",
            "defaults": {
                "enabled": False,
                "log_channel_id": None
            },
            "prompt": "Informe o canal de envio dos logs do formulario! (Escreva resetar para limpar).",
            "listener": """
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
"""
        },
        {
            "slug": "config_help_referral",
            "name": "Indicacao",
            "desc": "Sistema de rastreamento de indicacoes e convites do servidor.",
            "defaults": {
                "enabled": False,
                "log_channel_id": None
            },
            "prompt": "Informe o canal de logs do sistema de indicacao! (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if not cfg.get("enabled", False):
            return
        log_channel_id = cfg.get("log_channel_id")
        if log_channel_id:
            log_ch = member.guild.get_channel(log_channel_id)
            if log_ch:
                await log_ch.send(f"Entrada: {member.mention} entrou no servidor.")
"""
        },
        {
            "slug": "config_help_clsystem",
            "name": "Sistema de CL",
            "desc": "Sistema de controle e limpeza de chat automatizado.",
            "defaults": {
                "enabled": False,
                "log_channel_id": None
            },
            "prompt": "Informe o canal de logs do sistema de CL! (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        if message.content.startswith("!limpar"):
            try:
                deleted = await message.channel.purge(limit=100)
                log_channel_id = cfg.get("log_channel_id")
                if log_channel_id:
                    log_ch = message.guild.get_channel(log_channel_id)
                    if log_ch:
                        await log_ch.send(f"Sistema de CL: {message.author.mention} limpou {len(deleted)} mensagens.")
            except Exception:
                pass
"""
        },
        {
            "slug": "config_help_logs",
            "name": "Logs",
            "desc": "Auditoria automatica e registros gerais de eventos do servidor.",
            "defaults": {
                "enabled": False,
                "log_channel_id": None
            },
            "prompt": "Informe o canal de logs gerais! (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if not cfg.get("enabled", False):
            return
        log_channel_id = cfg.get("log_channel_id")
        if log_channel_id:
            log_ch = member.guild.get_channel(log_channel_id)
            if log_ch:
                await log_ch.send(f"Saida: {member.name} ({member.id}) saiu do servidor.")
"""
        },
        {
            "slug": "config_help_purge",
            "name": "Limpeza de Mensagens",
            "desc": "Limpa automaticamente mensagens antigas em canais selecionados.",
            "defaults": {
                "enabled": False,
                "channel_id": None,
                "days_limit": 7
            },
            "prompt": "Informe o canal e a idade maxima das mensagens (em dias)! Exemplo: #anuncios 7 (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        if message.content.startswith("!autopurge"):
            channel_id = cfg.get("channel_id")
            if channel_id and message.channel.id == channel_id:
                try:
                    await message.channel.purge(limit=100)
                except Exception:
                    pass
"""
        },
        {
            "slug": "config_help_tagcheck",
            "name": "Verificacao de Tag (Guilda)",
            "desc": "Atribui cargos automaticamente a utilizadores que usam a tag do servidor no status.",
            "defaults": {
                "enabled": False,
                "tag": "",
                "role_id": None
            },
            "prompt": "Informe a tag e o cargo associado! Exemplo: tag_servidor @Membro (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_presence_update(self, before: discord.Member, after: discord.Member) -> None:
        cfg = _cfg(self.bot, after.guild.id)
        if not cfg.get("enabled", False):
            return
        tag = cfg.get("tag")
        role_id = cfg.get("role_id")
        if not tag or not role_id:
            return
        
        role = after.guild.get_role(role_id)
        if not role:
            return
            
        custom_status = None
        for act in after.activities:
            if isinstance(act, discord.CustomActivity):
                custom_status = act.state
                break
                
        has_tag = custom_status and tag in custom_status
        if has_tag and role not in after.roles:
            try:
                await after.add_roles(role, reason="Uso da Tag da Guilda no status")
            except Exception:
                pass
        elif not has_tag and role in after.roles:
            try:
                await after.remove_roles(role, reason="Remocao da Tag da Guilda no status")
            except Exception:
                pass
"""
        },
        {
            "slug": "config_help_urlcheck",
            "name": "Verificacao de URL (Bio/Pronome)",
            "desc": "Verifica se os utilizadores possuem URLs suspeitas ou bloqueadas no seu perfil.",
            "defaults": {
                "enabled": False,
                "blocked_url": "",
                "action_role_id": None
            },
            "prompt": "Informe a URL bloqueada e o cargo punitivo! Exemplo: link_suspeito @Restrito (Escreva resetar para limpar).",
            "listener": """
    @commands.Cog.listener()
    async def on_presence_update(self, before: discord.Member, after: discord.Member) -> None:
        cfg = _cfg(self.bot, after.guild.id)
        if not cfg.get("enabled", False):
            return
        blocked_url = cfg.get("blocked_url", "")
        role_id = cfg.get("action_role_id")
        if not blocked_url or not role_id:
            return
        
        role = after.guild.get_role(role_id)
        if not role:
            return
            
        custom_status = None
        for act in after.activities:
            if isinstance(act, discord.CustomActivity):
                custom_status = act.state
                break
                
        has_url = custom_status and blocked_url in custom_status
        if has_url and role not in after.roles:
            try:
                await after.add_roles(role, reason="URL proibida no status")
            except Exception:
                pass
"""
        }
    ]

    print("Escrevendo os submodulos...")
    for sub in submodules:
        slug = sub["slug"]
        name = sub["name"]
        desc = sub["desc"]
        defaults = sub["defaults"]
        prompt = sub["prompt"]
        listener = sub["listener"]
        
        file_path = f"bot/exts/help_channels/{slug}.py"
        
        config_keys = [k for k in defaults.keys() if k != "enabled"]
        parse_logic = ""
        for k in config_keys:
            if k in ("role_id", "staff_role_id", "action_role_id", "mute_role_id"):
                parse_logic += f"""
            parsed_id = _parse_id(val)
            if parsed_id:
                role = interaction.guild.get_role(parsed_id)
                if role:
                    cfg["{k}"] = parsed_id
                    _save(view.bot)
                    await interaction.followup.send(f"Configuracao atualizada: {{role.name}}", ephemeral=True)
                else:
                    await interaction.followup.send("Cargo nao encontrado.", ephemeral=True)
            else:
                await interaction.followup.send("ID de cargo invalido.", ephemeral=True)
"""
            elif k in ("channel_id", "log_channel_id", "alert_channel_id", "hub_channel_id"):
                parse_logic += f"""
            parsed_id = _parse_id(val)
            if parsed_id:
                channel = interaction.guild.get_channel(parsed_id)
                if channel:
                    cfg["{k}"] = parsed_id
                    _save(view.bot)
                    await interaction.followup.send(f"Configuracao atualizada: {{channel.name}}", ephemeral=True)
                else:
                    await interaction.followup.send("Canal nao encontrado.", ephemeral=True)
            else:
                await interaction.followup.send("ID de canal invalido.", ephemeral=True)
"""
            elif k == "emojis":
                parse_logic += f"""
            parts = val.split()
            parsed_emojis = [p for p in parts if len(parts) > 1]
            cfg["emojis"] = parsed_emojis
            _save(view.bot)
            await interaction.followup.send(f"Emojis configurados: {{len(parsed_emojis)}}", ephemeral=True)
"""
            elif k in ("bots_to_monitor", "channels_to_hide", "roles_to_monitor"):
                parse_logic += f"""
            parts = val.split()
            parsed_ids = []
            for p in parts:
                p_id = _parse_id(p) or (int(p) if p.isdigit() else None)
                if p_id:
                    parsed_ids.append(p_id)
            cfg["{k}"] = parsed_ids
            _save(view.bot)
            await interaction.followup.send(f"Itens configurados: {{len(parsed_ids)}}", ephemeral=True)
"""
            elif k in ("message", "trigger", "response", "tag", "blocked_url"):
                parse_logic += f"""
            cfg["{k}"] = val
            _save(view.bot)
            await interaction.followup.send("Texto configurado com sucesso!", ephemeral=True)
"""
            elif k in ("reset_window", "days_limit"):
                parse_logic += f"""
            if val.isdigit():
                cfg["{k}"] = int(val)
                _save(view.bot)
                await interaction.followup.send("Tempo/limite configurado com sucesso!", ephemeral=True)
            else:
                await interaction.followup.send("Por favor envie um numero inteiro.", ephemeral=True)
"""
            elif k == "category_id":
                parse_logic += f"""
            if val.isdigit():
                cfg["category_id"] = int(val)
                _save(view.bot)
                await interaction.followup.send("Categoria configurada com sucesso!", ephemeral=True)
            else:
                await interaction.followup.send("ID de categoria invalido.", ephemeral=True)
"""

        code_content = f"""from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView, build_section_panel
from bot.exts.backend.menu import BackToModuleButton, HomeButton

MENU_INFO = []

SECTION = "{slug}"
TITLE = "{name}"
DESCRIPTION = "{desc}"

DEFAULTS: dict[str, Any] = {str(defaults)}

def _parse_id(text: str) -> int | None:
    text = text.strip()
    match = re.search(r"(\\d{{17,20}})", text)
    return int(match.group(1)) if match else None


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


def _fetch_config(bot: Any, guild_id: int) -> Any:
    return bot.get_guild_config(guild_id)


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


async def _refresh(interaction: discord.Interaction, view: "ConfigView") -> None:
    embed, new_view = await build_panel(
        interaction.guild,
        view.bot,
        _fetch_config(view.bot, interaction.guild_id),
        owner_id=view.owner_id,
    )
    await interaction.message.edit(embed=embed, view=new_view)


async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, ConfigView]:
    cfg = _cfg(bot, guild.id)
    enabled = cfg.get("enabled", False)

    embed = discord.Embed(
        title=TITLE,
        description=DESCRIPTION,
        color=0x2ECC71 if enabled else 0xE74C3C,
    )

    if owner_id:
        embed.add_field(
            name="Administrador",
            value=f"<@{{owner_id}}> ({{owner_id}})",
            inline=False,
        )

    status_text = "(Ativado)" if enabled else "(Desativado)"
    embed.add_field(name="Status do Sistema", value=f"| {{status_text}}", inline=False)

    lines = []
    for k, v in cfg.items():
        if k != "enabled":
            lines.append(f"{{k.replace('_', ' ').title()}}: `{{v if v is not None else 'Nao configurado'}}`")
    
    if lines:
        embed.add_field(name="Configuracoes do Modulo", value="\\n".join(lines), inline=False)

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)
    
    view = ConfigView(bot, owner_id or 0, "help_channels", guild_id=guild.id)
    return embed, view


class ConfigView(SectionConfigView):
    def __init__(
        self,
        bot: Any,
        owner_id: int,
        module_slug: str,
        *,
        guild_id: int | None = None,
    ) -> None:
        super().__init__(
            bot, owner_id, module_slug,
            section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS,
        )
        self.guild_id = guild_id

        voltar_btn: discord.ui.Item | None = None
        for child in list(self.children):
            self.remove_item(child)
            if isinstance(child, BackToModuleButton):
                child.row = 1
                voltar_btn = child

        cfg = _cfg(bot, guild_id) if guild_id is not None else dict(DEFAULTS)
        enabled = cfg.get("enabled", False)

        if voltar_btn is not None:
            voltar_btn.row = 1
            voltar_btn.style = discord.ButtonStyle.primary
            self.add_item(voltar_btn)
        else:
            btn = BackToModuleButton(module_slug)
            btn.row = 1
            btn.style = discord.ButtonStyle.primary
            self.add_item(btn)

        self.add_item(ToggleGeneralButton(enabled))
        if len(DEFAULTS.keys()) > 1:
            self.add_item(ConfigureButton())
        self.add_item(ResetAllButton())


class ToggleGeneralButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(view.bot)
        await _refresh(interaction, view)


class ConfigureButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Configurar",
            style=discord.ButtonStyle.secondary,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"Configurar — {{TITLE}}",
            description="{prompt}",
            color=0x3498DB,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)
        
        if val.lower() == "resetar":
            for k, v in DEFAULTS.items():
                if k != "enabled":
                    cfg[k] = v
            _save(view.bot)
            await interaction.followup.send("Configuracao restaurada para o padrao.", ephemeral=True)
        else:
            {parse_logic}

        await _refresh(interaction, view)


class ResetAllButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Resetar Configurações",
            style=discord.ButtonStyle.danger,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        await interaction.response.defer()
        view.bot.update_guild_config(interaction.guild.id, SECTION, dict(DEFAULTS))
        await _refresh(interaction, view)


class {name.replace(" ", "").replace("(", "").replace(")", "").replace("-", "")}Listener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
{listener}


async def setup(bot: Any) -> None:
    await bot.add_cog({name.replace(" ", "").replace("(", "").replace(")", "").replace("-", "")}Listener(bot))
"""

        with open(file_path, "w", encoding="utf-8") as f:
            f.write(code_content)

    # -----------------------------------------------------------------------
    # Atualiza config_help.py para listar todos os novos submodulos
    # -----------------------------------------------------------------------
    print("Atualizando config_help.py...")
    config_help_content = """from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = [
"""
    for sub in submodules:
        config_help_content += f"""    {{
        "name": "{sub['name']}",
        "emoji": "",
        "description": "{sub['desc'][:50]}...",
        "slug": "{sub['slug']}",
    }},
"""
    config_help_content += """]

SECTION = "help_channels"
TITLE = "Servidor"
DESCRIPTION = "Painel do Servidor - Configure todos os sistemas integrados."
DEFAULTS = {}

async def build_panel(guild, bot, config):
    return await build_section_panel(
        guild, bot, config, section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS
    )

class ConfigView(SectionConfigView):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot, owner_id, module_slug,
            section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS
        )
        self.clear_items()
"""

    with open("bot/exts/help_channels/config_help.py", "w", encoding="utf-8") as f:
        f.write(config_help_content)

    # -----------------------------------------------------------------------
    # Atualiza exts/backend/menu.py para mapear help_channels para "Servidor"
    # -----------------------------------------------------------------------
    print("Atualizando menu.py...")
    with open("bot/exts/backend/menu.py", "r", encoding="utf-8") as f:
        menu_content = f.read()

    # Mapear "help_channels" e "help-channels" para "Servidor"
    menu_content = menu_content.replace('"help_channels": "Canais de Ajuda",', '"help_channels": "Servidor",')
    menu_content = menu_content.replace('"help-channels": "Canais de Ajuda",', '"help-channels": "Servidor",')

    # Alterar descricao de help_channels
    menu_content = menu_content.replace(
        '"help_channels": "Canais de ajuda, foruns e tickets de suporte",',
        '"help_channels": "Configuracoes gerais do servidor",'
    )
    menu_content = menu_content.replace(
        '"help-channels": "Canais de ajuda, foruns e tickets de suporte",',
        '"help-channels": "Configuracoes gerais do servidor",'
    )

    # Alterar MODULE_EMBED_CONTENT para help_channels
    old_embed_text = """    "help_channels": (
        "Painel de Canais de Ajuda e Suporte",
        (
            "Bem-vindo ao Painel de Canais de Ajuda e Suporte.\\n"
            "Configure canais dedicados a pedidos de ajuda, foruns de discussao e tickets de suporte.\\n"
            "Organize o fluxo de assistencia para que nenhum pedido fique sem resposta."
        ),
    ),
    "help-channels": (
        "Painel de Canais de Ajuda e Suporte",
        (
            "Bem-vindo ao Painel de Canais de Ajuda e Suporte.\\n"
            "Configure canais dedicados a pedidos de ajuda, foruns de discussao e tickets de suporte.\\n"
            "Organize o fluxo de assistencia para que nenhum pedido fique sem resposta."
        ),
    ),"""

    new_embed_text = """    "help_channels": (
        "Painel do Servidor",
        (
            "Bem-vindo ao Painel do Servidor.\\n"
            "Este modulo permite gerenciar e configurar todos os sistemas integrados "
            "do servidor, incluindo cargos automaticos, reacoes, calls, cadastros e verificacoes."
        ),
    ),
    "help-channels": (
        "Painel do Servidor",
        (
            "Bem-vindo ao Painel do Servidor.\\n"
            "Este modulo permite gerenciar e configurar todos os sistemas integrados "
            "do servidor, incluindo cargos automaticos, reacoes, calls, cadastros e verificacoes."
        ),
    ),"""

    menu_content = menu_content.replace(old_embed_text, new_embed_text)

    with open("bot/exts/backend/menu.py", "w", encoding="utf-8") as f:
        f.write(menu_content)

    print("Sucesso! Todos os submodulos e configuracoes foram atualizados.")

if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
