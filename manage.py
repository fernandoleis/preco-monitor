"""Gerencia produtos pelo formulário do GitHub Actions ou CLI."""
import argparse
import os
from pathlib import Path

import yaml
from monitor import BASE, STORES, clean_url, load_config, normalized, parse_price, validate_config


def manage(cfg, *, action, pid, name="", terms="", voltage="110/127", target="", urls="", minimum="100"):
    existing = next((p for p in cfg["produtos"] if p["id"] == pid), None)
    if action in ("pausar", "ativar"):
        if not existing:
            raise ValueError("ID não encontrado")
        existing["ativo"] = action == "ativar"
        return validate_config(cfg)
    if action != "cadastrar":
        raise ValueError("Ação inválida")
    if existing:
        raise ValueError("ID já cadastrado. Use outro ID para novo produto; edite config.yaml para ajustes.")
    if not name.strip() or not terms.strip():
        raise ValueError("Para cadastrar, informe nome e termos (marca e modelo separados por vírgulas)")
    required = [t.strip() for t in terms.split(",") if normalized(t)]
    if not required:
        raise ValueError("Informe marca e modelo")
    def money(value):
        if not value.strip():
            return None
        price = parse_price(value)
        if price is None:
            raise ValueError("Preço inválido")
        return price
    links = []
    for url in urls.replace("\n", ";").split(";"):
        if url.strip():
            url = clean_url(url.strip())
            links.append({"nome": url.split("/")[2], "url": url})
    cfg["produtos"].append({"id": pid, "nome": name.strip(), "ativo": True,
                            "busca": " ".join(required), "termos_obrigatorios": required,
                            "voltagem": voltage, "preco_minimo_plausivel": money(minimum),
                            "preco_alvo": money(target), "menor_preco_conhecido": None,
                            "busca_automatica": True, "pelando": True, "lojas_busca": list(STORES), "lojas": links})
    return validate_config(cfg)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=BASE / "config.yaml")
    args = p.parse_args()
    cfg = manage(load_config(args.config), action=os.environ["PRODUCT_ACTION"], pid=os.environ["PRODUCT_ID"],
                 name=os.getenv("PRODUCT_NAME", ""), terms=os.getenv("PRODUCT_TERMS", ""),
                 voltage=os.getenv("PRODUCT_VOLTAGE", "110/127"), target=os.getenv("PRODUCT_TARGET", ""),
                 urls=os.getenv("PRODUCT_URLS", ""), minimum=os.getenv("PRODUCT_MINIMUM", "100"))
    temp = args.config.with_suffix(".yaml.tmp")
    temp.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    temp.replace(args.config)
    print("Configuração salva. Histórico anterior preservado.")


if __name__ == "__main__":
    main()
