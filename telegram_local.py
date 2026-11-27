"""Leitor local de grupos/canais. Nenhuma conversa individual é consultada."""
import argparse
import asyncio
import io
import json
import logging
import os
import re
import secrets
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import requests
import yaml
from telethon import TelegramClient, errors, types, functions
from telethon.sessions import StringSession

import private_store
from monitor import load_config, send_telegram, state_key, validate_config
from telegram_offers import extract_offer, fresh, offer_key, offer_message

ROOT = Path(__file__).resolve().parent
REPO = 'https://raw.githubusercontent.com/fernandoleis/preco-monitor/main/'
logging.getLogger('telethon').setLevel(logging.CRITICAL)


def client_for(credentials, *, authorization=False):
    client = TelegramClient(StringSession(credentials.get('session', '')), int(credentials['api_id']),
                            credentials['api_hash'], receive_updates=authorization, flood_sleep_threshold=0,
                            request_retries=1, connection_retries=2, device_model='Monitor Precos Fernando')
    client.session.save_entities = False
    return client


def settings(sync=False):
    if sync:
        r = requests.get(REPO + 'config.yaml', timeout=20)
        r.raise_for_status()
        cfg = yaml.safe_load(r.content)
        validate_config(cfg)
        return cfg
    return load_config(ROOT / 'config.yaml')


def bot_ready(credentials):
    token, chat = credentials['bot_token'], credentials['chat_id']
    for method, payload in [('getMe', {}), ('getChat', {'chat_id': chat})]:
        r = requests.post(f'https://api.telegram.org/bot{token}/{method}', json=payload, timeout=20)
        data = r.json()
        if not r.ok or not data.get('ok'):
            raise ValueError('Bot ou destinatário inválido; abra o bot e use /start.')
        if method == 'getChat' and data['result'].get('type') != 'private':
            raise ValueError('O destino dos alertas deve ser sua conversa privada com o bot.')


async def prepare_login(client):
    login = await client.qr_login()
    # A confirmação pode chegar entre o timeout e a renovação do QR code.
    response = login._resp
    if isinstance(response, types.auth.LoginTokenMigrateTo):
        await client._switch_dc(response.dc_id)
        response = await client(functions.auth.ImportLoginTokenRequest(response.token))
    if isinstance(response, types.auth.LoginTokenSuccess):
        return None
    if not isinstance(response, types.auth.LoginToken):
        raise ValueError('Resposta de autorização não reconhecida.')
    return login


async def collect(private, cfg):
    credentials = private_store.read(private / 'credentials.dpapi')
    if not credentials or not credentials.get('session'):
        raise ValueError('Autorize o leitor pelo QR code primeiro.')
    state = private_store.read(private / 'reader-state.dpapi', {})
    now = datetime.now(timezone.utc).isoformat()
    if state.get('retry_after') and state['retry_after'] > now:
        return {'status': 'aguardando limite do Telegram', 'fontes': 0, 'ofertas': 0}
    products = [p for p in cfg['produtos'] if p.get('ativo', True)]
    os.environ['TELEGRAM_BOT_TOKEN'] = credentials['bot_token']
    os.environ['TELEGRAM_CHAT_ID'] = credentials['chat_id']
    seen, pending = state.setdefault('seen', {}), state.setdefault('pending', {})
    active = {state_key(p) for p in products}
    for key, item in list(pending.items()):
        if item['product'] not in active or not fresh(item['date'], now, 24):
            del pending[key]
        elif send_telegram(item['text']):
            del pending[key]
            private_store.write(private / 'reader-state.dpapi', state)
    # Evitar repetir ofertas que o coletor público já enviou.
    try:
        r = requests.get(REPO + 'state.json', timeout=15)
        r.raise_for_status()
        for ps in r.json().get('produtos', {}).values():
            seen.update({k: v for k, v in ps.get('telegram_vistos', {}).items() if fresh(v, now, 24)})
    except (requests.RequestException, ValueError):
        pass
    client = client_for(credentials)
    count = offers = failures = 0
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise ValueError('Sessão revogada; faça a autorização novamente.')
        me = await client.get_me()
        if str(me.id) != str(credentials['chat_id']):
            raise ValueError('A conta autorizada não corresponde ao destinatário dos alertas.')
        sources = {}
        async for dialog in client.iter_dialogs():
            if dialog.is_group or dialog.is_channel:
                sources[dialog.id] = (dialog.entity, dialog.name)
        for handle in cfg.get('telegram_publico', {}).get('canais', []):
            try:
                entity = await client.get_entity(handle)
                from telethon.utils import get_peer_id
                sources[get_peer_id(entity)] = (entity, '@' + handle)
                await asyncio.sleep(0.5)
            except (errors.ChannelPrivateError, errors.UsernameInvalidError, errors.UsernameNotOccupiedError):
                failures += 1
        cursors = state.setdefault('cursors', {})
        ordered = list(sources.items())
        start = state.get('next_source', 0) % max(1, len(ordered))
        rotated = ordered[start:] + ordered[:start]
        for offset, (source_id, (entity, name)) in enumerate(rotated):
            try:
                for product in products:
                    pk = state_key(product)
                    cursor_key = str(source_id) + ':' + pk
                    previous = cursors.get(cursor_key, 0)
                    newest = previous
                    query = product.get('telegram_busca') or product['termos_obrigatorios'][-1]
                    async for message in client.iter_messages(entity, search=query, min_id=previous, limit=None):
                        if not message.date or not fresh(message.date.isoformat(), now, 24):
                            break
                        newest = max(newest, message.id)
                        text = message.raw_text or ''
                        username = getattr(entity, 'username', None)
                        link = f'https://t.me/{username}/{message.id}' if username else f'https://t.me/c/{abs(source_id) - 1000000000000}/{message.id}' if source_id < -1000000000000 else ''
                        links = [e.url for e in (message.entities or []) if isinstance(e, types.MessageEntityTextUrl)]
                        offer = extract_offer(text, product, source=name, url=link, date=message.date.isoformat(), links=links)
                        if offer is None:
                            continue
                        signature = offer_key(product, offer)
                        if signature in seen and fresh(seen[signature], now, 24):
                            continue
                        pending[signature] = {'text': offer_message(offer, product.get('voltagem', '110/127')), 'date': now, 'product': pk}
                        seen[signature] = now
                        private_store.write(private / 'reader-state.dpapi', state)
                        if send_telegram(pending[signature]['text']):
                            del pending[signature]
                            offers += 1
                            private_store.write(private / 'reader-state.dpapi', state)
                    cursors[cursor_key] = newest
                    await asyncio.sleep(0.7)
                count += 1
                state['next_source'] = (start + offset + 1) % max(1, len(ordered))
                private_store.write(private / 'reader-state.dpapi', state)
            except (errors.ChannelPrivateError, errors.ChatAdminRequiredError, errors.ChatIdInvalidError):
                failures += 1
                state['next_source'] = (start + offset + 1) % max(1, len(ordered))
        state.pop('retry_after', None)
    except errors.FloodWaitError as e:
        state['retry_after'] = (datetime.now(timezone.utc) + timedelta(seconds=e.seconds + 10)).isoformat()
        failures += 1
    finally:
        await client.disconnect()
        state['seen'] = {k: d for k, d in seen.items() if fresh(d, now, 48)}
        state['last_run'] = now
        state['summary'] = {'fontes': count, 'ofertas': offers, 'indisponiveis': failures}
        private_store.write(private / 'reader-state.dpapi', state)
    return state['summary']


def setup(private, port, code_login=False):
    """Formulário só em loopback; chaves e sessão nunca voltam ao navegador."""
    import qrcode
    guard = secrets.token_urlsafe(32)
    status = {'phase': 'form', 'message': 'Configure as credenciais locais.'}
    qr_png = b''
    password_queue = []
    phone_queue = []
    code_queue = []

    async def password_login(client):
        status.update(phase='password', message='Digite aqui a senha de verificação em duas etapas do Telegram. Ela não será salva.')
        while True:
            if password_queue:
                password = password_queue.pop(0)
                try:
                    await client.sign_in(password=password)
                    return
                except errors.PasswordHashInvalidError:
                    status['message'] = 'Senha incorreta. Tente novamente.'
                finally:
                    password = None
            await asyncio.sleep(0.5)

    async def authorize(credentials):
        nonlocal qr_png
        client = client_for(credentials, authorization=True)
        try:
            await client.connect()
            if code_login and await client.get_me() is None:
                status.update(phase='phone', message='Informe o telefone da sua conta Telegram para receber o código de login.')
                while not phone_queue:
                    await asyncio.sleep(0.3)
                phone = phone_queue.pop(0)
                sent = await client.send_code_request(phone)
                status.update(phase='code', message='Digite o código recebido na conversa oficial Telegram, no aplicativo. Não compartilhe o código no chat do Codex.')
                while True:
                    if code_queue:
                        code = code_queue.pop(0)
                        try:
                            await client.sign_in(phone=phone, code=code, phone_code_hash=sent.phone_code_hash)
                            break
                        except errors.PhoneCodeInvalidError:
                            status['message'] = 'Código incorreto. Confira a mensagem mais recente do Telegram.'
                        except errors.SessionPasswordNeededError:
                            await password_login(client)
                            break
                        finally:
                            code = None
                    await asyncio.sleep(0.3)
                phone = None
            status.update(phase='qr', message='No celular: Telegram > Configurações > Dispositivos > Conectar dispositivo. Leia o QR code abaixo.')
            while await client.get_me() is None:
                login = await prepare_login(client)
                if login is None:
                    break
                waiting = asyncio.create_task(login.wait(timeout=30))
                await asyncio.sleep(0)  # Registrar o evento antes de exibir o QR code.
                buf = io.BytesIO()
                qrcode.make(login.url).save(buf, format='PNG')
                # Guardar a chave local cifrada permite retomar uma confirmação tardia.
                credentials['session'] = client.session.save()
                private_store.write(private / 'setup-state.dpapi', credentials)
                qr_png = buf.getvalue()
                try:
                    await waiting
                    break
                except asyncio.TimeoutError:
                    continue
                except errors.SessionPasswordNeededError:
                    qr_png = b''
                    await password_login(client)
                    break
                finally:
                    if not waiting.done():
                        waiting.cancel()
            me = await client.get_me()
            if me is None:
                raise ValueError('O Telegram ainda não confirmou a autorização.')
            if str(me.id) != str(credentials['chat_id']):
                await client.log_out()
                raise ValueError('Autorize a mesma conta que recebe os alertas do bot.')
            credentials['session'] = client.session.save()
            private_store.write(private / 'credentials.dpapi', credentials)
            qr_png = b''
            status.update(phase='done', message='Conta autorizada. Sessão cifrada neste Windows. O leitor está pronto para a primeira coleta.')
        except Exception as e:
            import traceback
            status['diagnostic'] = {'type': type(e).__name__, 'attribute': getattr(e, 'name', None),
                'frames': [(Path(f.filename).name, f.lineno, f.name) for f in traceback.extract_tb(e.__traceback__)]}
            qr_png = b''
            try:
                credentials['session'] = client.session.save()
                private_store.write(private / 'setup-state.dpapi', credentials)
            except Exception:
                pass
            status.update(phase='error', message='Autorização não concluída (' + type(e).__name__ + '). Recarregue a página e tente novamente.')
        finally:
            await client.disconnect()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def safe(self):
            expected = f'127.0.0.1:{port}'
            return self.headers.get('Host') == expected and self.headers.get('Origin', 'http://' + expected) == 'http://' + expected

        def respond(self, body, kind='text/html; charset=utf-8', code=200):
            if isinstance(body, str):
                body = body.encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', kind)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self.safe():
                return self.respond('Acesso recusado', code=403)
            if self.path == '/status':
                return self.respond(json.dumps(status), 'application/json')
            if self.path.startswith('/qr.png'):
                return self.respond(qr_png, 'image/png') if qr_png else self.respond('', code=404)
            if self.path != '/':
                return self.respond('', code=404)
            self.respond('''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Monitor de Preços — Telegram local</title>
<style>body{font:18px system-ui;max-width:720px;margin:36px auto;padding:16px;background:#f5f7fa;color:#182536}label{display:block;margin:14px 0}input{display:block;width:95%;padding:9px}button{padding:12px;background:#1579b8;color:white;border:0;border-radius:6px}img{max-width:340px}#password{display:none}</style>
<h1>Monitor de Preços</h1><p>Leitura de grupos e canais do Telegram. Conversas individuais ficam fora da coleta. Chaves e sessão são cifradas pelo Windows neste computador.</p>
<form id="setup" method="post" action="/setup" autocomplete="off"><input type="hidden" name="guard" value="''' + guard + '''">
<label>API ID<input name="api_id" type="password" required></label><label>API hash<input name="api_hash" type="password" required></label>
<label>Token do bot de alertas<input name="bot_token" type="password" required></label><label>ID da sua conversa com o bot<input name="chat_id" type="password" required></label>
<button>Guardar neste Windows e gerar QR code</button></form><p id="status"></p><img id="qr" hidden alt="QR code para autorizar o leitor do Telegram">
<form id="password" method="post" action="/password" autocomplete="off"><input type="hidden" name="guard" value="''' + guard + '''"><label>Senha de verificação em duas etapas<input name="password" type="password" required></label><button>Autorizar</button></form>
<form id="phone" method="post" action="/phone" autocomplete="off" hidden><input type="hidden" name="guard" value="''' + guard + '''"><label>Telefone com código do país<input name="phone" type="tel" placeholder="+55…" required></label><button>Receber código no Telegram</button></form>
<form id="code" method="post" action="/code" autocomplete="off" hidden><input type="hidden" name="guard" value="''' + guard + '''"><label>Código recebido no Telegram<input name="code" type="password" inputmode="numeric" required></label><button>Confirmar código</button></form>
<script>async function poll(){let s=await(await fetch('/status')).json();document.querySelector('#status').textContent=s.message;document.querySelector('#setup').hidden=!['form','error'].includes(s.phase);document.querySelector('#password').style.display=s.phase==='password'?'block':'none';for(let id of ['phone','code'])document.getElementById(id).hidden=s.phase!==id;let q=document.querySelector('#qr');q.hidden=s.phase!=='qr';if(!q.hidden)q.src='/qr.png?t='+Date.now();}setInterval(poll,2000);poll();</script></html>''')

        def do_POST(self):
            if not self.safe() or int(self.headers.get('Content-Length', 0)) > 8192:
                return self.respond('Acesso recusado', code=403)
            data = parse_qs(self.rfile.read(int(self.headers.get('Content-Length', 0))).decode())
            if not secrets.compare_digest(data.get('guard', [''])[0], guard):
                return self.respond('Acesso recusado', code=403)
            if self.path == '/setup' and status['phase'] in ('form', 'error'):
                values = {k: data.get(k, [''])[0].strip() for k in ('api_id', 'api_hash', 'bot_token', 'chat_id')}
                if not (values['api_id'].isdigit() and re.fullmatch('[a-fA-F0-9]{32}', values['api_hash']) and re.fullmatch(r'\d+:[A-Za-z0-9_-]{25,}', values['bot_token']) and values['chat_id'].isdigit()):
                    return self.respond('Revise os campos; nenhuma credencial foi salva.', code=400)
                try:
                    bot_ready(values)
                except Exception:
                    return self.respond('Não foi possível validar o bot e a conversa. Volte e revise os campos.', code=400)
                status.update(phase='connecting', message='Conectando ao Telegram…')
                threading.Thread(target=lambda: asyncio.run(authorize(values)), daemon=True).start()
            elif self.path == '/password' and status['phase'] == 'password':
                password_queue.append(data.get('password', [''])[0])
            elif self.path == '/phone' and status['phase'] == 'phone':
                phone = data.get('phone', [''])[0].strip()
                if not re.fullmatch(r'\+?\d{10,15}', phone):
                    return self.respond('Telefone inválido', code=400)
                phone_queue.append(phone)
                status.update(phase='connecting',message='Solicitando o código ao Telegram…')
            elif self.path == '/code' and status['phase'] == 'code':
                code_queue.append(data.get('code', [''])[0].strip())
            else:
                return self.respond('Etapa inválida', code=409)
            self.send_response(303)
            self.send_header('Location', '/')
            self.end_headers()

    resumed = private_store.read(private / 'credentials.dpapi') or private_store.read(private / 'setup-state.dpapi')
    if resumed:
        threading.Thread(target=lambda: asyncio.run(authorize(resumed)), daemon=True).start()
    print(f'Configuração local em http://127.0.0.1:{port}/', flush=True)
    ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--setup', action='store_true')
    parser.add_argument('--code-login', action='store_true', help='Autorizar com código do Telegram em vez de QR code')
    parser.add_argument('--sync-config', action='store_true', help='Ler os produtos atuais do repositório público')
    parser.add_argument('--private-dir', type=Path, default=ROOT / 'runtime')
    parser.add_argument('--port', type=int, default=8768)
    args = parser.parse_args()
    args.private_dir.mkdir(parents=True, exist_ok=True)
    if args.setup:
        setup(args.private_dir, args.port, args.code_login)
    else:
        try:
            result = asyncio.run(collect(args.private_dir, settings(args.sync_config)))
            print(json.dumps(result, ensure_ascii=False))
        except Exception as e:
            print('Leitura local não concluída: ' + type(e).__name__)
            raise SystemExit(1)


if __name__ == '__main__':
    main()
