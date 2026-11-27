"""Lê prévias públicas t.me/s; não usa sessão nem publica dados de grupos privados."""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlencode

import requests
from bs4 import BeautifulSoup

from monitor import enqueue, elapsed_hours, report, state_key
from telegram_offers import extract_offer, fresh, offer_key, offer_message


def fetch_channel(handle, products, pages=3):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", handle):
        raise ValueError("Canal público inválido")
    # Busca por modelo também encontra ofertas que já saíram da primeira página.
    queries = list(dict.fromkeys(p.get("telegram_busca") or p["termos_obrigatorios"][-1] for p in products))
    messages = {}
    with requests.Session() as session:
        for query in queries:
            before = None
            for _ in range(pages):
                params = {"q": query}
                if before:
                    params["before"] = before
                r = session.get(f"https://t.me/s/{handle}", params=params,
                                headers={"User-Agent": "Mozilla/5.0"}, timeout=(7, 20), allow_redirects=False)
                r.raise_for_status()
                if r.is_redirect:
                    raise ValueError("Prévia pública indisponível")
                r.encoding = "utf-8"
                soup = BeautifulSoup(r.text, "html.parser")
                if not soup.select_one('.tgme_channel_info') or not soup.select_one('.tgme_channel_history'):
                    raise ValueError("Prévia pública não reconhecida")
                ids = []
                for item in soup.select('.tgme_widget_message[data-post]'):
                    post = item["data-post"]
                    if not re.fullmatch(re.escape(handle) + r"/\d+", post, re.I):
                        continue
                    mid = int(post.split("/")[-1])
                    ids.append(mid)
                    content = item.select_one('.tgme_widget_message_text')
                    date = item.select_one('time[datetime]')
                    if not content or not date:
                        continue
                    # Capturar links reais de entidades, inclusive links curtos de afiliados.
                    links = [a["href"] for a in content.select('a[href]') if a["href"].startswith(('http://','https://'))]
                    # Preservar quebras de linha para associar códigos e condições aos preços.
                    for br in content.find_all('br'):
                        br.replace_with('\n')
                    messages[post] = {"texto": content.get_text('', strip=False), "data": date["datetime"],
                                      "url": "https://t.me/" + post, "links": links, "id": mid}
                if not ids or before == min(ids):
                    break
                before = min(ids)
                oldest = min((m["data"] for m in messages.values()), default=None)
                if oldest and not fresh(oldest, datetime.now(timezone.utc).isoformat(), 24):
                    break
                more = soup.select_one('.tme_messages_more[data-before]')
                if not more:
                    break
    return list(messages.values())


def update(cfg, products, state, now, dry=False):
    settings = cfg.get("telegram_publico", {})
    if not settings.get("ativo", False) or not products:
        return
    channels = list(dict.fromkeys(settings.get("canais", [])))
    source_state = state.setdefault("telegram_publico", {})
    def read(handle):
        try:
            return handle, fetch_channel(handle, products, pages=settings.get("paginas_por_canal", 3)), None
        except (requests.RequestException, ValueError, KeyError):
            return handle, [], "prévia pública bloqueada/indisponível"
    with ThreadPoolExecutor(max_workers=3) as pool:
        readings = list(pool.map(read, channels))
    for handle, messages, error in readings:
        cs = source_state.setdefault(handle, {})
        cs.update({"verificado_em": now, "erro": error, "mensagens_lidas": len(messages)})
        for prod in products:
            pk = state_key(prod)
            pstate = state["produtos"].setdefault(pk, {"menor_preco": None, "ultimo_visto": None, "historico": [], "lojas": {}})
            seen = pstate.setdefault("telegram_vistos", {})
            failure_key = pk + ":falha-telegram-" + handle
            if error:
                cs.setdefault("falha_desde", now)
                if elapsed_hours(cs["falha_desde"], now) >= 6 and not cs.get("falha_avisada"):
                    enqueue(state, failure_key, f"⚠️ Não consigo consultar o canal público @{handle} há pelo menos 6h.", now)
                continue
            state["pendentes"].pop(failure_key, None)
            for msg in messages:
                if not fresh(msg["data"], now, settings.get("idade_maxima_horas", 24)):
                    continue
                offer = extract_offer(msg["texto"], prod, source="@" + handle, url=msg["url"], date=msg["data"], links=msg["links"])
                if offer is None:
                    continue
                signature = offer_key(prod, offer)
                if signature in seen and fresh(seen[signature], now, 24):
                    continue
                key = pk + ":telegram-" + signature
                enqueue(state, key, offer_message(offer, prod.get("voltagem", "110/127")), now)
                seen[signature] = now
            pstate["telegram_vistos"] = {sig: date for sig, date in seen.items() if fresh(date, now, 48)}
        if error:
            if cs.get("falha_desde") and elapsed_hours(cs["falha_desde"], now) >= 6:
                cs["falha_avisada"] = True
            report(f"- ⚠️ Telegram @{handle}: {error}")
        else:
            cs.pop("falha_desde", None)
            cs.pop("falha_avisada", None)
            report(f"- ✅ Telegram @{handle}: {len(messages)} mensagens consultadas para os modelos ativos.")
