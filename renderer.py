"""Fallback de navegador padrão. Não resolve captcha nem usa técnicas de disfarce."""
from urllib.parse import urlsplit


def render_page(url, allowed_hosts):
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                context = browser.new_context(locale="pt-BR")
                page = context.new_page()
                # Não seguir redirecionamento do documento principal para validação de bot ou login.
                def route_document(route):
                    request = route.request
                    if request.is_navigation_request() and request.frame == page.main_frame:
                        p = urlsplit(request.url)
                        if p.scheme != "https" or p.hostname not in allowed_hosts:
                            route.abort()
                            return
                    route.continue_()
                page.route("**/*", route_document)
                response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
                if response is None or response.status >= 400:
                    raise ValueError("Navegador: acesso recusado")
                # O HTML das páginas públicas pode ser hidratado depois do primeiro carregamento.
                try:
                    page.wait_for_load_state("networkidle", timeout=7000)
                except Exception:
                    pass
                title = page.title().lower()
                if any(term in title for term in ("just a moment", "access denied", "captcha", "robot", "não é possível acessar")):
                    raise ValueError("Navegador: validação de bot, sem tentativa de resolução")
                return page.content(), page.url
            finally:
                browser.close()
    except Exception as exc:
        # Não despejar conteúdo da página, URLs de validação ou tracebacks nos logs.
        raise ValueError("Página indisponível mesmo com navegador padrão") from None
