"""Mostra o chat_id dos grupos em que o bot recebeu mensagens.

1. Adicione o bot ao grupo "Viagem Canada".
2. Envie qualquer mensagem no grupo (ex.: /start@NomeDoBot).
3. Rode:  python scripts/get_chat_id.py SEU_TOKEN_DO_BOT
"""
import json
import sys
import urllib.request

if len(sys.argv) != 2:
    sys.exit(__doc__)

with urllib.request.urlopen(f"https://api.telegram.org/bot{sys.argv[1]}/getUpdates", timeout=30) as r:
    data = json.loads(r.read().decode())

chats = {}
for upd in data.get("result", []):
    msg = upd.get("message") or upd.get("my_chat_member") or upd.get("channel_post") or {}
    chat = msg.get("chat")
    if chat:
        chats[chat["id"]] = (chat.get("title") or chat.get("username") or "", chat.get("type"))

if not chats:
    print("Nenhuma mensagem recebida ainda. Envie uma mensagem no grupo e rode de novo.")
for cid, (title, kind) in chats.items():
    print(f"{cid}\t{kind}\t{title}")
