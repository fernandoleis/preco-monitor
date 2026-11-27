import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import monitor as m
import requests
from manage import manage

PRODUCT = {"id": "wap-w3", "nome": "WAP W3 127V", "termos_obrigatorios": ["wap", "spot cleaner", "w3"],
           "voltagem": "110/127", "preco_minimo_plausivel": 300, "pelando": False, "lojas": [
               {"nome": "Loja", "url": "https://www.lojadomecanico.com.br/produto/1/wap"}]}


def page(title="WAP Spot Cleaner W3 127V", price="600.00", stock="InStock", extra=None):
    product = {"@type": "Product", "name": title, "offers": {"@type": "Offer", "price": price,
               "priceCurrency": "BRL", "availability": "https://schema.org/" + stock}}
    return '<h1>' + title + '</h1><script type="application/ld+json">' + json.dumps([product, *(extra or [])]) + '</script>'


def state():
    return {"produtos": {}, "pendentes": {}}


class ExtractionTests(unittest.TestCase):
    def test_browser_fallback_validates_rendered_product(self):
        response = requests.Response()
        response.status_code = 403
        error = requests.HTTPError(response=response)
        with patch.object(m, 'get_page', side_effect=error), patch.dict(m.os.environ, {'MONITOR_BROWSER':'1'}), patch('renderer.render_page', return_value=(page(), PRODUCT['lojas'][0]['url'])):
            self.assertEqual(m.fetch_price(PRODUCT, PRODUCT['lojas'][0])['preco'], 600)

    def test_browser_fallback_does_not_accept_220v(self):
        with patch.object(m, 'get_page', side_effect=ValueError('blocked')), patch.dict(m.os.environ, {'MONITOR_BROWSER':'1'}), patch('renderer.render_page', return_value=(page(title='WAP Spot Cleaner W3 220V'), PRODUCT['lojas'][0]['url'])):
            self.assertIsNone(m.fetch_price(PRODUCT, PRODUCT['lojas'][0])['preco'])

    def test_current_product_only(self):
        other = {"@type": "Product", "name": "WAP Spot Cleaner W3 220V", "offers": {
            "@type": "Offer", "price": "399", "priceCurrency": "BRL", "availability": "https://schema.org/InStock"}}
        self.assertEqual(m.extract_price(page(extra=[other]), PRODUCT), (600.0, None))

    def test_voltage_and_model_guard(self):
        for title in ("WAP Spot Cleaner W3 220V", "WAP Spot Cleaner W3", "WAP Spot Cleaner W2 127V",
                      "WAP Spot Cleaner W3 127/220V", "WAP Spot Cleaner W3 110V 220V"):
            with self.subTest(title=title):
                self.assertIsNone(m.extract_price(page(title=title), PRODUCT)[0])
        self.assertEqual(m.extract_price(page(title="WAP Spot Cleaner W3 110V"), PRODUCT)[0], 600)

    def test_no_stock_no_price_even_with_meta(self):
        for stock in ("OutOfStock", "PreOrder", "Discontinued", "SoldOut", ""):
            html = page(stock=stock) + '<meta property="product:price:amount" content="499">'
            self.assertIsNone(m.extract_price(html, PRODUCT)[0])

    def test_no_installment_nan_or_wrong_currency(self):
        for price in ("59.90", "NaN", "inf", "0", "-400"):
            self.assertIsNone(m.extract_price(page(price=price), PRODUCT)[0])
        self.assertIsNone(m.extract_price(page().replace('"BRL"', '"USD"'), PRODUCT)[0])

    def test_brl_parsing(self):
        self.assertEqual(m.parse_price("R$ 1.299,90"), 1299.9)
        self.assertEqual(m.parse_price("1299.90"), 1299.9)
        self.assertIsNone(m.parse_price(True))

    def test_block_page_has_no_price(self):
        self.assertIsNone(m.extract_price('<h1>Access denied</h1>', PRODUCT)[0])

    def test_offer_variant_and_aggregate_guard(self):
        html = page().replace('"price": "600.00"', '"price": "600.00", "name": "WAP Spot Cleaner W3 220V"')
        self.assertIsNone(m.extract_price(html, PRODUCT)[0])
        html = page().replace('"@type": "Offer"', '"@type": "AggregateOffer"')
        self.assertIsNone(m.extract_price(html, PRODUCT)[0])

    def test_selectors_need_stock(self):
        html = '<h1>WAP Spot Cleaner W3 110V</h1><b id="price">R$ 500,00</b><button id="buy">Comprar</button>'
        self.assertIsNone(m.extract_price(html, PRODUCT, {"seletor": "#price"})[0])
        self.assertEqual(m.extract_price(html, PRODUCT, {"seletor": "#price", "seletor_estoque": "#buy"})[0], 500)


class StateTests(unittest.TestCase):
    def test_baseline_drop_tie_and_return(self):
        self.assertEqual(m.evaluate({}, PRODUCT, 600), [])
        self.assertEqual(m.evaluate({"menor_preco": 600, "ultimo_visto": 600}, PRODUCT, 599), ["novo menor preço"])
        self.assertEqual(m.evaluate({"menor_preco": 599, "ultimo_visto": 599}, PRODUCT, 599), [])
        self.assertEqual(m.evaluate({"menor_preco": 599, "ultimo_visto": 650}, PRODUCT, 599), ["empatou com o menor"])

    def test_product_and_voltage_separate_history(self):
        other = {**PRODUCT, "voltagem": "220"}
        self.assertNotEqual(m.state_key(PRODUCT), m.state_key(other))
        other = {**PRODUCT, "termos_obrigatorios": ["brastemp", "bro85"]}
        self.assertNotEqual(m.state_key(PRODUCT), m.state_key(other))

    def test_corrupt_state_not_silently_reset(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'state.json'
            path.write_text('{bad')
            with self.assertRaises(ValueError):
                m.read_state(path)

    def test_failed_telegram_keeps_pending_and_dedupes(self):
        s = state()
        cfg = {"produtos": [copy.deepcopy(PRODUCT)]}
        price = {**PRODUCT["lojas"][0], "preco": 600, "erro": None}
        with patch.object(m, 'fetch_price', return_value=price), patch.object(m, 'report'), patch.dict(m.os.environ, {}, clear=True):
            m.run(cfg, s)
            self.assertFalse(s['pendentes'])
            price['preco'] = 500
            m.run(cfg, s)
            self.assertEqual(len(s['pendentes']), 1)
            m.run(cfg, s)
            self.assertEqual(len(s['pendentes']), 1)
            saved = []
            with patch.dict(m.os.environ, {'TELEGRAM_BOT_TOKEN':'fake', 'TELEGRAM_CHAT_ID':'fake'}), patch.object(m, 'send_telegram', return_value=True) as sender:
                m.run(cfg, s, save=lambda x:saved.append(copy.deepcopy(x)))
                self.assertEqual(sender.call_count, 1)
                self.assertFalse(s['pendentes'])
                self.assertTrue(saved)

    def test_check_is_read_only(self):
        cfg = {"produtos": [copy.deepcopy(PRODUCT)]}
        s = state()
        with patch.object(m, 'fetch_price', return_value={**PRODUCT['lojas'][0], 'preco':600, 'erro':None}), patch.object(m, 'report'), patch.object(m, 'send_telegram') as send:
            saved = []
            m.run(cfg, s, dry=True, save=lambda x:saved.append(x))
            self.assertEqual(saved, [])
            send.assert_not_called()

    def test_failure_after_real_six_hours_and_recovery(self):
        s = state()
        cfg = {"produtos": [copy.deepcopy(PRODUCT)]}
        result = {**PRODUCT['lojas'][0], 'preco': None, 'erro':'HTTP 403'}
        with patch.object(m, 'fetch_price', return_value=result), patch.object(m, 'report'), patch.dict(m.os.environ, {}, clear=True):
            with patch.object(m, 'timestamp', return_value='2026-11-27T10:00:00+00:00'):
                m.run(cfg, s)
            self.assertFalse(s['pendentes'])
            with patch.object(m, 'timestamp', return_value='2026-11-27T15:59:00+00:00'):
                m.run(cfg, s)
            self.assertFalse(s['pendentes'])
            with patch.object(m, 'timestamp', return_value='2026-11-27T16:01:00+00:00'):
                m.run(cfg, s)
                self.assertEqual(len(s['pendentes']), 1)
                m.run(cfg, s)
                self.assertEqual(len(s['pendentes']), 1)
                result.update(preco=600, erro=None)
                m.run(cfg, s)
                self.assertFalse(s['pendentes'])


class DynamicTests(unittest.TestCase):
    def test_add_refrigerator_pause_old_and_keep_history(self):
        cfg = {"produtos": [copy.deepcopy(PRODUCT)]}
        cfg = manage(cfg, action='cadastrar', pid='geladeira-bro85', name='Geladeira Brastemp BRO85',
                     terms='Brastemp,BRO85', voltage='110/127', target='3500', minimum='1500')
        self.assertEqual(cfg['produtos'][1]['termos_obrigatorios'], ['Brastemp','BRO85'])
        cfg = manage(cfg, action='pausar', pid='wap-w3')
        self.assertFalse(cfg['produtos'][0]['ativo'])
        self.assertTrue(cfg['produtos'][1]['ativo'])

    def test_reject_duplicate_and_unsafe_urls(self):
        with self.assertRaises(ValueError):
            manage({'produtos':[copy.deepcopy(PRODUCT)]}, action='cadastrar', pid='wap-w3')
        for url in ('http://127.0.0.1/x', 'https://www.magazineluiza.com.br.evil.com/x',
                    'https://user:pass@www.extra.com.br/x', 'https://api.telegram.org/x'):
            with self.assertRaises(ValueError):
                m.clean_url(url)

    def test_search_links_not_search_prices(self):
        html = '<a href="/wap-spot-cleaner-w3-127v/p/abc/ep/exca/">WAP Spot Cleaner W3 127V R$ 1,00</a>'
        html += '<a href="https://evil.com/p/a">WAP Spot Cleaner W3</a>'
        with patch.object(m, 'get_page', return_value=(html, 'https://www.magazineluiza.com.br/busca/wap/')):
            links, error = m.search_links(PRODUCT, 'magalu')
            self.assertIsNone(error)
            self.assertEqual(len(links), 1)
            self.assertNotIn('preco', links[0])


if __name__ == '__main__':
    unittest.main()
