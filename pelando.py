"""Leitura das páginas públicas do Pelando; não acessa carrinho nem aplica cupons."""
import hashlib
import os
import re
from urllib.parse import quote_plus, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup


def get_pelando_page(url):
    if urlsplit(url).scheme != "https" or urlsplit(url).hostname != "www.pelando.com.br":
        raise ValueError("URL fora do Pelando")
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "pt-BR,pt;q=0.9"},
                         timeout=(7, 20), allow_redirects=False)
        r.raise_for_status()
        if r.is_redirect:
            raise ValueError("Pelando redirecionou a consulta")
        r.encoding = "utf-8"
        if '<h1' not in r.text:
            raise ValueError("Página pública não disponível no HTML")
        return r.text
    except (requests.RequestException, ValueError):
        if os.getenv("MONITOR_BROWSER") != "1":
            raise
        from renderer import render_page
        html, _ = render_page(url, ["www.pelando.com.br"])
        return html


def search_url(prod):
    return "https://www.pelando.com.br/busca/" + quote_plus(prod.get("busca") or " ".join(prod["termos_obrigatorios"]))


def candidates(html, base):
    soup = BeautifulSoup(html, "html.parser")
    # Sem cards pode ser busca vazia legítima ou uma página de bloqueio.
    if not soup.find("h1") or "resultado" not in (soup.title.get_text().lower() if soup.title else ""):
        raise ValueError("Página de busca do Pelando não reconhecida")
    found = {}
    for a in soup.select('h3 a[href*="/d/"]'):
        if a.get("data-inactive") == "true":
            continue
        url = urljoin(base, a["href"])
        if urlsplit(url).hostname == "www.pelando.com.br":
            found[url] = a.get_text(" ", strip=True)
    return found


def parse_deal(html, prod, url):
    # Import local para evitar dependência circular ao executar monitor.py.
    from monitor import identity_error, jsonld_nodes, normalized, parse_price
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    if not h1:
        raise ValueError("Página de promoção do Pelando não reconhecida")
    if h1.get("data-inactive") == "true" or soup.select_one('[data-clickout][data-status="expired"]'):
        return None
    # Estado ativo deve aparecer no botão de saída para a loja.
    action = soup.select_one('[data-clickout][data-status="active"]')
    if not action:
        return None
    title = h1.get_text(" ", strip=True)
    # Não aceitar termos que aparecem só em comentários ou em anúncios recomendados.
    if any(" " + normalized(t) + " " not in " " + normalized(title) + " " for t in prod["termos_obrigatorios"]):
        return None
    content = soup.select_one('.content-renderer')
    description = content.get_text(" ", strip=True) if content else ""
    # Voltagem pode estar na descrição do autor, mas nunca nos comentários.
    if identity_error(title + " " + description, prod):
        return None
    price_el = soup.select_one('.price')
    raw = price_el.get_text(" ", strip=True) if price_el else ""
    # No Pelando há preços inteiros brasileiros (4.499), além de preços com centavos.
    raw = raw.replace("R$", "").replace(" ", "").strip()
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", raw):
        raw = raw.replace(".", "")
    price = parse_price(raw)
    if price is None or price < (prod.get("preco_minimo_plausivel") or 0):
        return None
    coupon_el = soup.select_one('[data-coupon-code], [data-coupon], .coupon-code, input[readonly]')
    coupon = action.get("data-code")
    if coupon_el and not coupon:
        coupon = (coupon_el.get("data-coupon-code") or coupon_el.get("data-coupon")
                  or coupon_el.get("value") or coupon_el.get_text(" ", strip=True))
    if not coupon:
        match = re.search(r"(?:cupom|c[oó]digo)\s*[:=\-]?\s*[\"']?([A-Z0-9][A-Z0-9_-]{3,30})\b", description)
        coupon = match.group(1) if match else None
    date = next((n.get("datePublished") for n in jsonld_nodes(soup) if n.get("@type") == "DiscussionForumPosting"), None)
    return {"titulo": title, "preco_publicado": price, "cupom": coupon,
            "condicoes": description[:650], "publicado_em": date,
            "loja": action.get("data-store-name", "não informada"), "url": url}


def scan(prod):
    from monitor import normalized
    url = search_url(prod)
    html = get_pelando_page(url)
    links = candidates(html, url)
    # A busca já vem ordenada por mais recentes; limitar para não sobrecarregar o site.
    results, errors = [], []
    selected = [(link, title) for link, title in links.items() if all(
        " " + normalized(term) + " " in " " + normalized(title) + " " for term in prod["termos_obrigatorios"])]
    for link, _ in selected[:8]:
        try:
            deal = parse_deal(get_pelando_page(link), prod, link)
            if deal:
                results.append(deal)
        except (requests.RequestException, ValueError):
            errors.append("falha ao verificar uma promoção candidata")
    if errors and not results:
        raise ValueError("Pelando: falha ao abrir promoções candidatas")
    return results


def update(prod, ps, state, key, now):
    from monitor import brl, elapsed_hours, enqueue, report
    pelando_state = ps.setdefault("pelando", {"vistos": {}})
    pending_failure = key + ":falha-pelando"
    try:
        deals = scan(prod)
    except (requests.RequestException, ValueError):
        pelando_state.setdefault("falha_desde", now)
        report(f"- ⚠️ Pelando / {prod['nome']}: leitura bloqueada/indisponível.")
        if elapsed_hours(pelando_state["falha_desde"], now) >= 6 and not pelando_state.get("falha_avisada"):
            enqueue(state, pending_failure, f"⚠️ Pelando: falha de leitura de {prod['nome']} há pelo menos 6h.\n{search_url(prod)}", now)
            pelando_state["falha_avisada"] = True
        return False
    pelando_state.pop("falha_desde", None)
    pelando_state.pop("falha_avisada", None)
    state["pendentes"].pop(pending_failure, None)
    pelando_state["verificado_em"] = now
    views = pelando_state["vistos"]
    for deal in deals:
        # Ignorar anúncios muito antigos mesmo se ainda não marcados como expirados.
        if not deal["publicado_em"]:
            continue
        try:
            if elapsed_hours(deal["publicado_em"].replace("Z", "+00:00"), now) > 7 * 24:
                continue
        except ValueError:
            continue
        old = views.get(deal["url"])
        changed = not old or old["preco"] != deal["preco_publicado"] or old.get("cupom") != deal["cupom"]
        pkey = key + ":pelando-" + hashlib.sha256(deal["url"].encode()).hexdigest()[:12]
        if changed:
            lines = ["🎟️ Promoção publicada no Pelando", deal["titulo"],
                     f"Preço anunciado: {brl(deal['preco_publicado'])} | {deal['loja']}",
                     "Cupom: " + (deal["cupom"] or "veja as condições na publicação")]
            if deal["condicoes"]:
                lines.append("Condições: " + deal["condicoes"])
            lines.extend([deal["url"], f"Voltagem filtrada: {prod.get('voltagem')}. Confira o modelo, a voltagem, o cupom e o total no carrinho. Preço não validado na loja."])
            enqueue(state, pkey, "\n".join(lines), now)
            views[deal["url"]] = {"preco": deal["preco_publicado"], "cupom": deal["cupom"], "em": now}
    # Cancelar aviso pendente se a promoção já sumiu/expirou na próxima varredura.
    live_keys = {key + ":pelando-" + hashlib.sha256(d['url'].encode()).hexdigest()[:12] for d in deals}
    for pkey in list(state['pendentes']):
        if pkey.startswith(key + ':pelando-') and pkey not in live_keys:
            del state['pendentes'][pkey]
    pelando_state["vistos"] = dict(list(views.items())[-1000:])
    report(f"- 🎟️ Pelando / {prod['nome']}: {len(deals)} promoções ativas compatíveis encontradas.")
    return True
