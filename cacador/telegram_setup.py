"""Descobre o seu TELEGRAM_CHAT_ID.

1. Crie o bot com o @BotFather e copie o token.
2. Mande qualquer mensagem pro seu bot no Telegram.
3. Rode:  TELEGRAM_BOT_TOKEN=seu_token python -m cacador.telegram_setup
"""
import os
import sys

import httpx


def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        sys.exit("Defina TELEGRAM_BOT_TOKEN antes de rodar.")
    data = httpx.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20).json()
    chats = {}
    for upd in data.get("result", []):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat")
        if chat:
            chats[chat["id"]] = chat.get("username") or chat.get("title") or chat.get("first_name")
    if not chats:
        sys.exit("Nenhuma conversa encontrada. Mande uma mensagem pro bot e rode de novo.")
    for cid, name in chats.items():
        print(f"TELEGRAM_CHAT_ID={cid}   ({name})")


if __name__ == "__main__":
    main()
