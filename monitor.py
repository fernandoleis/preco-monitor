#!/usr/bin/env python3
"""Monitor configurável de produtos, com validação e alertas persistentes."""
import argparse
import hashlib
import json
import math
import os
import re
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode, urljoin, urlsplit, urlunsplit

import requests
import yaml
from bs4 import BeautifulSoup

BASE = Path(__file__).resolve().parent
HEADERS = {"User-Agent": "Mozilla/5.0",
           "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8"}
STORES = {
    "magalu": {"nome": "Magalu", "dominios": ["www.magazineluiza.com.br", "m.magazineluiza.com.br"],
               "busca": "https://www.magazineluiza.com.br/busca/{slug}/"},
    "casas_bahia": {"nome": "Casas Bahia", "dominios": ["www.casasbahia.com.br"],
                    "busca": "https://www.casasbahia.com.br/{slug}/b"},
    "extra": {"nome": "Extra", "dominios": ["www.extra.com.br"],
              "busca": "https://www.extra.com.br/{slug}/b"},
    "ponto": {"nome": "Ponto Frio", "dominios": ["www.pontofrio.com.br", "www.ponto.com.br"],
              "busca": "https://www.pontofrio.com.br/{slug}/b"},
    "mecanico": {"nome": "Loja do Mecânico", "dominios": ["www.lojadomecanico.com.br"],
                 "busca": "https://www.lojadomecanico.com.br/busca?{query}"},
}


def normalized(value):
    return " ".join(re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", str(value))
                             .encode("ascii", "ignore").decode().lower()))


def parse_price(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).replace("R$", "").replace("\xa0", "").replace(" ", "").strip()
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        result = float(text)
        return round(result, 2) if math.isfinite(result) and result > 0 else None
    except (ValueError, TypeError):
        return None


def brl(value):
    return "R$ " + f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def elapsed_hours(since, now):
    return (datetime.fromisoformat(now) - datetime.fromisoformat(since)).total_seconds() / 3600


def atomic_json(path, data):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def read_state(path):
    # Estado inválido é um erro: não apagar silenciosamente o histórico.
    if not Path(path).exists():
        return {"produtos": {}, "pendentes": {}}
    state = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(state, dict) or not isinstance(state.get("produtos"), dict):
        raise ValueError("state.json inválido; restaure uma versão do histórico no GitHub")
    state.setdefault("pendentes", {})
    return state


def store_for_url(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ValueError("Use uma URL HTTPS pública de uma das lojas suportadas")
    for key, store in STORES.items():
        if parsed.hostname in store["dominios"]:
            return key
    raise ValueError("Domínio fora das lojas suportadas")


def clean_url(url):
    store_for_url(url)
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path, p.query, ""))


def get_page(url):
    # Validar cada redirecionamento antes de seguir, sem executar scripts das lojas.
    key = store_for_url(url)
    with requests.Session() as session:
        for _ in range(5):
            r = session.get(url, headers=HEADERS, timeout=(7, 20), allow_redirects=False)
            if r.is_redirect:
                url = urljoin(url, r.headers["Location"])
                if store_for_url(url) != key:
                    raise ValueError("Redirecionamento para outra loja recusado")
                continue
            r.raise_for_status()
            if not r.encoding or r.encoding.lower() == "iso-8859-1":
                r.encoding = r.apparent_encoding or "utf-8"
            return r.text, url
    raise ValueError("Redirecionamentos demais")


def validate_config(cfg):
    if not isinstance(cfg, dict) or not isinstance(cfg.get("produtos"), list):
        raise ValueError("config.yaml deve conter uma lista produtos")
    ids = set()
    if len(cfg["produtos"]) > 30:
        raise ValueError("Máximo de 30 produtos cadastrados")
    for prod in cfg["produtos"]:
        pid = prod.get("id", "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", pid) or pid in ids:
            raise ValueError("IDs devem ser únicos e conter letras minúsculas, números e hífens")
        ids.add(pid)
        if not prod.get("nome") or not prod.get("termos_obrigatorios"):
            raise ValueError(f"{pid}: informe nome e termos_obrigatorios (marca e modelo)")
        if not isinstance(prod["termos_obrigatorios"], list) or any(not normalized(t) for t in prod["termos_obrigatorios"]):
            raise ValueError(f"{pid}: termos_obrigatorios deve ser lista de termos não vazios")
        if prod.get("voltagem", "110/127") not in ("110/127", "220", "bivolt", "nao-se-aplica"):
            raise ValueError(f"{pid}: voltagem inválida")
        if prod.get("ativo", True) not in (True, False):
            raise ValueError(f"{pid}: ativo deve ser true ou false")
        for field in ("preco_minimo_plausivel", "preco_alvo", "menor_preco_conhecido"):
            if prod.get(field) is not None and parse_price(prod[field]) is None:
                raise ValueError(f"{pid}: {field} deve ser um número positivo")
        if any(key not in STORES for key in prod.get("lojas_busca", STORES)):
            raise ValueError(f"{pid}: loja de busca desconhecida")
        if len(prod.get("lojas", [])) > 15:
            raise ValueError(f"{pid}: máximo de 15 URLs fixas")
        for store in prod.get("lojas", []):
            clean_url(store["url"])
    return cfg


def load_config(path):
    return validate_config(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


def type_is(node, name):
    value = node.get("@type", [])
    return name in (value if isinstance(value, list) else [value])


def jsonld_nodes(soup):
    def descend(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from descend(child)
        elif isinstance(value, list):
            for child in value:
                yield from descend(child)
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            yield from descend(json.loads(tag.string or tag.get_text()))
        except (ValueError, TypeError):
            continue


def identity_error(title, prod):
    text = " " + normalized(title) + " "
    for term in prod["termos_obrigatorios"]:
        if " " + normalized(term) + " " not in text:
            return "marca/modelo não corresponde aos termos obrigatórios"
    volts = {int(v) for v in re.findall(r"(?<!\d)(110|127|220)\s*[vV](?![a-zA-Z])", title)}
    # Também reconhecer 110/220V ou 127/220 volts como ambíguo.
    volts.update(int(v) for v in re.findall(r"(?<!\d)(110|127|220)\s*[/|-]\s*(?:110|127|220)\s*[vV]", title))
    voltage = prod.get("voltagem", "110/127")
    if voltage == "110/127" and (not volts.intersection({110, 127}) or 220 in volts or "bivolt" in text):
        return "voltagem 110V/127V não confirmada ou ambígua"
    if voltage == "220" and (220 not in volts or volts.intersection({110, 127}) or "bivolt" in text):
        return "voltagem 220V não confirmada ou ambígua"
    if voltage == "bivolt" and "bivolt" not in text:
        return "bivolt não confirmado"
    return None


def offers_of(value):
    if isinstance(value, list):
        for item in value:
            yield from offers_of(item)
    elif isinstance(value, dict):
        # Ignorar aggregate lowPrice: pode misturar vendedores ou variantes.
        if type_is(value, "Offer") or ("price" in value and not type_is(value, "AggregateOffer")):
            yield value
        if "offers" in value:
            yield from offers_of(value["offers"])


def extract_price(html, prod, loja=None):
    """Só lê ofertas do produto principal validado, nunca recomendações."""
    loja = loja or {}
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    title = h1.get_text(" ", strip=True) if h1 else ""
    if not title:
        tag = soup.find("meta", property="og:title")
        title = tag.get("content", "") if tag else ""
    error = identity_error(title, prod)
    if error:
        return None, error
    products = [node for node in jsonld_nodes(soup) if type_is(node, "Product")]
    matched = [p for p in products if not identity_error(p.get("name", ""), prod)]
    prices, blocked_stock = [], False
    for product in matched:
        for offer in offers_of(product.get("offers", [])):
            stock = str(offer.get("availability", "")).split("/")[-1]
            if stock != "InStock":
                blocked_stock = blocked_stock or bool(stock)
                continue
            if offer.get("priceCurrency") != "BRL":
                continue
            if str(offer.get("itemCondition", "NewCondition")).split("/")[-1] != "NewCondition":
                continue
            # Oferta com nome próprio de outra variante não é herdada do pai.
            if offer.get("name") and identity_error(offer["name"], prod):
                continue
            price = parse_price(offer.get("price"))
            if price:
                prices.append(price)
    # Fallback explícito para lojas sem JSON-LD: preço e estoque devem ser delimitados.
    if not prices and loja.get("seletor") and loja.get("seletor_estoque") and not blocked_stock:
        stock = soup.select_one(loja["seletor_estoque"])
        el = soup.select_one(loja["seletor"])
        if stock and not stock.has_attr("disabled") and stock.get("aria-disabled") != "true" and el:
            raw = el.get("content") or el.get_text(" ", strip=True)
            money = re.search(r"R\$\s*([\d.]+,\d{2})", raw)
            price = parse_price(money.group(1) if money else raw)
            if price:
                prices.append(price)
    minimum = prod.get("preco_minimo_plausivel") or 0
    prices = [p for p in prices if p >= minimum]
    if not prices:
        reason = "sem estoque" if blocked_stock else "preço/estoque BRL não confirmado (possível bloqueio ou JavaScript)"
        return None, reason
    return min(prices), None


def fetch_price(prod, loja):
    error = None
    try:
        html, final_url = get_page(loja["url"])
        price, error = extract_price(html, prod, loja)
        if price is not None:
            return {**loja, "url": final_url, "preco": price, "erro": None}
    except requests.HTTPError as exc:
        error = f"HTTP {exc.response.status_code}"
    except (requests.RequestException, ValueError, KeyError):
        error = "falha de rede, redirecionamento ou seletor inválido"
    if os.getenv("MONITOR_BROWSER") == "1":
        from renderer import render_page
        try:
            allowed = STORES[store_for_url(loja["url"])]["dominios"]
            html, final_url = render_page(loja["url"], allowed)
            price, rendered_error = extract_price(html, prod, loja)
            return {**loja, "url": final_url, "preco": price, "erro": rendered_error}
        except ValueError:
            error += "; navegador também indisponível"
    return {**loja, "preco": None, "erro": error}


def search_links(prod, key):
    store = STORES[key]
    terms = prod.get("busca") or " ".join(prod["termos_obrigatorios"])
    voltage = prod.get("voltagem", "110/127")
    terms += {"110/127": " 127v", "220": " 220v", "bivolt": " bivolt"}.get(voltage, "")
    url = store["busca"].format(slug=quote(normalized(terms).replace(" ", "+")), query=urlencode({"q": terms}))
    try:
        html, final_url = get_page(url)
        soup = BeautifulSoup(html, "html.parser")
        found = {}
        for anchor in soup.find_all("a", href=True):
            link = urljoin(final_url, anchor["href"])
            try:
                if store_for_url(link) != key or not re.search(r"/(?:p|produto)/", urlsplit(link).path):
                    continue
            except ValueError:
                continue
            label = normalized(anchor.get_text(" ", strip=True) + " " + urlsplit(link).path)
            if all(" " + normalized(t) + " " in " " + label + " " for t in prod["termos_obrigatorios"]):
                # Sem query de afiliado/rastreamento; a voltagem será verificada na página do produto.
                p = urlsplit(link)
                link = urlunsplit((p.scheme, p.netloc, p.path, "", ""))
                found[link] = {"nome": store["nome"] + " (busca)", "url": link}
            if len(found) >= 2:
                break
        return list(found.values()), None if found else "busca sem links compatíveis"
    except (requests.RequestException, ValueError, KeyError):
        return [], "busca bloqueada ou indisponível; use URLs fixas"


def discover(prod, ps, now, force=False):
    discovery = ps.setdefault("descoberta", {})
    if not force and discovery.get("em") and elapsed_hours(discovery["em"], now) < 24:
        return discovery.get("links", []), discovery.get("erros", {})
    links, errors = [], {}
    for key in prod.get("lojas_busca", list(STORES)):
        found, error = search_links(prod, key)
        links.extend(found)
        if error:
            errors[STORES[key]["nome"]] = error
    discovery.update({"em": now, "links": links, "erros": errors})
    return links, errors


def fingerprint(prod):
    # Trocar modelo/voltagem com o mesmo id também separa o histórico.
    identity = [sorted(normalized(t) for t in prod["termos_obrigatorios"]), prod.get("voltagem", "110/127")]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:16]


def state_key(prod):
    return prod["id"] + ":" + fingerprint(prod)


def evaluate(ps, prod, price):
    lows = [p for p in (ps.get("menor_preco"), prod.get("menor_preco_conhecido")) if p is not None]
    moved = price != ps.get("ultimo_visto")
    reasons = []
    if moved and lows and price <= min(lows):
        reasons.append("novo menor preço" if price < min(lows) else "empatou com o menor")
    if moved and prod.get("preco_alvo") and price <= prod["preco_alvo"]:
        reasons.append("atingiu o preço-alvo")
    return reasons


def send_telegram(text):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True}, timeout=20)
        ok = r.ok and r.json().get("ok") is True
        if not ok:
            print(f"Telegram: envio recusado (HTTP {r.status_code}); verifique os secrets e /start.")
        return ok
    except (requests.RequestException, ValueError):
        # Não imprimir exceções com a URL, pois ela contém o token.
        print("Telegram: envio falhou; será tentado novamente na próxima execução.")
        return False


def enqueue(state, key, text, now):
    state["pendentes"][key] = {"texto": text, "em": now}


def flush_pending(state, now, save):
    if not os.getenv("TELEGRAM_BOT_TOKEN") or not os.getenv("TELEGRAM_CHAT_ID"):
        print("Telegram pendente de configuração: coleta e histórico continuam ativos.")
        return
    for key, item in list(state["pendentes"].items()):
        expired_price = (key.endswith(":preco") or ":pelando-" in key or ":telegram-" in key) and elapsed_hours(item["em"], now) > 24
        if expired_price or send_telegram(item["texto"]):
            del state["pendentes"][key]
            save(state)  # persistir confirmação a cada envio


def report(text):
    print(text)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def run(cfg, state, *, dry=False, force_discovery=False, only=None, save=lambda s: None):
    now = timestamp()
    fail_hours = cfg.get("configuracoes", {}).get("alertar_falha_apos_horas", 6)
    active = [p for p in cfg["produtos"] if p.get("ativo", True) and (not only or p["id"] == only)]
    all_active_keys = {state_key(p) for p in cfg["produtos"] if p.get("ativo", True)}
    for key in list(state["pendentes"]):
        if key.rsplit(":", 1)[0] not in all_active_keys:
            del state["pendentes"][key]
    if cfg.get("telegram_publico", {}).get("ativo", False):
        from telegram_public import update
        update(cfg, active, state, now, dry=dry)
    total_ok = total_failed = 0
    for prod in active:
        key = state_key(prod)
        ps = state["produtos"].setdefault(key, {"menor_preco": None, "ultimo_visto": None,
                                              "historico": [], "lojas": {}})
        ps.update({"nome": prod["nome"], "voltagem": prod.get("voltagem"), "verificado_em": now})
        if prod.get("pelando", True):
            from pelando import update
            update(prod, ps, state, key, now)
        stores = list(prod.get("lojas", []))
        if prod.get("busca_automatica", False) or force_discovery:
            links, errors = discover(prod, ps, now, force_discovery)
            stores.extend(links)
            for name, error in errors.items():
                print(f"Busca {prod['id']} / {name}: {error}")
        stores = list({clean_url(store["url"]): store for store in stores}.values())
        if not stores:
            report(f"⚠️ {prod['nome']}: nenhuma URL encontrada. Cadastre URLs fixas ou revise a busca.")
            total_failed += 1
            ps.setdefault("busca_falha_desde", now)
            if elapsed_hours(ps["busca_falha_desde"], now) >= fail_hours and not ps.get("busca_falha_avisada"):
                enqueue(state, key + ":falha-busca", f"⚠️ {prod['nome']}\nNenhuma página de produto foi encontrada há pelo menos {fail_hours}h. Adicione URLs fixas no GitHub ou revise os termos de busca.", now)
                ps["busca_falha_avisada"] = True
            continue
        ps.pop("busca_falha_desde", None)
        ps.pop("busca_falha_avisada", None)
        state["pendentes"].pop(key + ":falha-busca", None)
        with ThreadPoolExecutor(max_workers=4) as pool:
            readings = list(pool.map(lambda store: fetch_price(prod, store), stores))
        good = []
        for original_store, reading in zip(stores, readings):
            url = reading["url"]
            # Usar URL originalmente cadastrada como chave, mesmo após redirect.
            original = original_store["url"]
            ls = ps["lojas"].setdefault(original, {})
            ls.update({"nome": reading["nome"], "verificado_em": now, "erro": reading["erro"]})
            pending_key = key + ":falha-" + hashlib.sha256(original.encode()).hexdigest()[:12]
            if reading["preco"] is None:
                total_failed += 1
                ls.setdefault("falha_desde", now)
                report(f"- ⚠️ {prod['nome']} / {reading['nome']}: {reading['erro']}")
                if elapsed_hours(ls["falha_desde"], now) >= fail_hours and not ls.get("falha_avisada"):
                    enqueue(state, pending_key, f"⚠️ {prod['nome']}\n{reading['nome']}: falha de leitura há pelo menos {fail_hours}h.\n{reading['erro']}\n{url}", now)
                    ls["falha_avisada"] = True
            else:
                total_ok += 1
                ls.pop("falha_desde", None)
                ls.pop("falha_avisada", None)
                state["pendentes"].pop(pending_key, None)
                ls.update({"ultimo_preco": reading["preco"], "sucesso_em": now})
                good.append(reading)
                report(f"- ✅ {prod['nome']} / {reading['nome']}: {brl(reading['preco'])}")
        if not good:
            continue
        best = min(good, key=lambda r: r["preco"])
        price = best["preco"]
        reasons = evaluate(ps, prod, price)
        pkey = key + ":preco"
        if price != ps.get("ultimo_visto"):
            state["pendentes"].pop(pkey, None)  # não enviar oferta antiga que já subiu
            ps["historico"].append([now, price, best["nome"]])
            ps["historico"] = ps["historico"][-4000:]
        if reasons:
            previous = ps.get("menor_preco")
            body = [f"🔥 {prod['nome']}", f"{brl(price)} em {best['nome']}", " / ".join(reasons)]
            if previous:
                body.append(f"Menor observado anterior: {brl(previous)}")
            body.extend(["", *[f"• {r['nome']}: {brl(r['preco'])}" for r in sorted(good, key=lambda r:r["preco"])], "", best["url"], "Preço sem frete e sem cupons de carrinho/app."])
            enqueue(state, pkey, "\n".join(body), now)
        if ps["menor_preco"] is None or price < ps["menor_preco"]:
            ps.update({"menor_preco": price, "menor_em": now, "menor_loja": best["nome"]})
        ps.update({"ultimo_visto": price, "ultima_url": best["url"]})
    report(f"\nLeituras válidas: {total_ok}. Falhas/indisponibilidades: {total_failed}.")
    if not dry:
        save(state)
        flush_pending(state, now, save)
        save(state)
    elif not total_ok and active:
        return 2
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="somente ler, sem salvar ou alertar")
    parser.add_argument("--discover", action="store_true", help="refazer busca de URLs agora")
    parser.add_argument("--product", help="id do produto")
    parser.add_argument("--test-telegram", action="store_true")
    parser.add_argument("--config", type=Path, default=BASE / "config.yaml")
    parser.add_argument("--state", type=Path, default=BASE / "state.json")
    args = parser.parse_args()
    if args.test_telegram:
        return 0 if send_telegram("✅ Monitor de preços: teste de entrega no Telegram.") else 1
    cfg = load_config(args.config)
    if args.product and not any(p["id"] == args.product for p in cfg["produtos"]):
        raise ValueError("Produto não cadastrado")
    state = read_state(args.state)
    return run(cfg, state, dry=args.check, force_discovery=args.discover, only=args.product,
               save=lambda s: atomic_json(args.state, s))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, yaml.YAMLError) as exc:
        print(f"Erro de configuração/estado: {exc}", file=sys.stderr)
        sys.exit(1)
