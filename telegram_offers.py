"""Filtra mensagens de ofertas sem seguir links nem executar conteúdo das mensagens."""
import hashlib
import json
import re
from datetime import datetime, timezone

from monitor import brl, elapsed_hours, identity_error, normalized, parse_price, state_key


def product_text(text):
    return re.sub(r"spot\s*cleaner", "spot cleaner", text, flags=re.I)


def advertised_price(text, minimum):
    candidates = []
    for match in re.finditer(r"R\$\s*(\d[\d.]*?(?:,\d{2}|\.\d{2})?)(?![\d.,])", text, re.I):
        before = normalized(text[max(0, match.start() - 45):match.start()])
        after = normalized(text[match.end():match.end() + 14])
        if re.search(r"\b(?:\d{1,2}\s*x|parcela|frete|desconto|cupom|acima de|compras de|de)\s*$", before):
            continue
        if re.match(r"(?:off|de desconto|por unidade|cada|por litro)\b", after):
            continue
        raw = match.group(1)
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", raw):
            raw = raw.replace(".", "")
        price = parse_price(raw)
        if price and price >= minimum:
            explicit = bool(re.search(r"\b(?:por|apenas|somente|sai por|a partir de)\s*$", before))
            candidates.append((not explicit, price))
    return min(candidates)[1] if candidates else None


def extract_offer(text, prod, *, url="", source="", date=None, links=None):
    canonical = product_text(text)
    if identity_error(canonical, prod):
        return None
    if re.search(r"\b(?:expirad[ao]s?|esgotad[ao]s?|encerrad[ao]s?|acabou)\b", normalized(text)):
        return None
    price = advertised_price(text, prod.get("preco_minimo_plausivel") or 0)
    if price is None:
        return None
    coupons = []
    for line in text.splitlines():
        if re.search(r"cup(?:om|ons)|codigo|\d+\s*%\s*off", normalized(line)):
            coupons.append(line.strip()[:220])
    # Incluir linha seguinte: muitos canais publicam o código depois de "Use o cupom:".
    rows = text.splitlines()
    for i, line in enumerate(rows[:-1]):
        if re.search(r"cup(?:om|ons)\s*[:：]?\s*$", normalized(line)):
            coupons.append(rows[i + 1].strip()[:160])
    coupons = list(dict.fromkeys(c for c in coupons if c))[:5]
    found_links = list(links or [])
    found_links += re.findall(r"https?://[^\s<>\"']+", text)
    found_links = list(dict.fromkeys(l.rstrip('.,);') for l in found_links if l.startswith(('https://', 'http://'))))[:8]
    return {"produto": prod["nome"], "preco": price, "cupom": " | ".join(coupons),
            "fonte": source, "url": url, "data": date, "links": found_links,
            "condicoes": text[:1100]}


def offer_key(prod, offer):
    # Mesmo produto/preço/cupom não deve gerar alertas repetidos em vários canais.
    value = [state_key(prod), offer["preco"], normalized(offer["cupom"])]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()[:24]


def fresh(date, now, hours=24):
    try:
        age = elapsed_hours(date.replace("Z", "+00:00"), now)
        return -0.1 <= age <= hours
    except (ValueError, TypeError, AttributeError):
        return False


def offer_message(offer, voltage):
    lines = ["🎟️ Oferta encontrada no Telegram", offer["produto"],
             "Preço anunciado: " + brl(offer["preco"]), "Fonte: " + offer["fonte"],
             "Voltagem filtrada: " + voltage]
    if offer["cupom"]:
        lines.append("Cupom/condições: " + offer["cupom"])
    lines.append(offer["condicoes"][:800])
    lines.extend(offer["links"][:4])
    if offer["url"]:
        lines.append("Publicação: " + offer["url"])
    lines.append("Preço e voltagem conforme a publicação. Confira o modelo, a opção selecionada e o total com cupom no carrinho.")
    return "\n".join(lines)[:3900]
