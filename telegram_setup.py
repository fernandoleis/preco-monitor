"""Execute localmente. Descobre chat_id sem colocar token no navegador ou logs."""
import getpass
import secrets
import time

import requests


def main():
    token = getpass.getpass("Token recebido do BotFather (não será exibido): ").strip()
    code = secrets.token_hex(6)
    print(f"Abra SEU bot no Telegram e envie exatamente: /start {code}")
    print("Aguardando até 3 minutos. Não envie essa frase a outros bots.")
    for _ in range(9):
        try:
            response = requests.get(f"https://api.telegram.org/bot{token}/getUpdates",
                                    params={"timeout": 15, "allowed_updates": '["message"]'}, timeout=20)
            data = response.json()
            if not data.get("ok"):
                print("Telegram recusou o token ou o bot já usa webhook. Verifique no BotFather.")
                return 1
            for update in data.get("result", []):
                message = update.get("message", {})
                if message.get("text") == f"/start {code}" and message.get("chat", {}).get("type") == "private":
                    print("TELEGRAM_CHAT_ID:", message["chat"]["id"])
                    print("Salve este número e o token em Settings > Secrets and variables > Actions.")
                    return 0
            time.sleep(2)
        except (requests.RequestException, ValueError):
            print("Falha de comunicação com Telegram. Nenhum token foi gravado.")
            return 1
    print("Não encontrei a mensagem. Execute novamente e envie a nova frase ao bot.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
