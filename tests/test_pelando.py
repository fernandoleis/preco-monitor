import copy
import json
import unittest
from unittest.mock import patch

import pelando
from test_monitor import PRODUCT

URL = 'https://www.pelando.com.br/d/wap-w3-127v-teste'


def deal(title='WAP Spot Cleaner W3 127V', status='active', inactive='false', price='499,90'):
    return f'''<h1 data-inactive="{inactive}">{title}</h1>
    <a data-clickout="true" data-status="{status}" data-code="WAP20" data-store-name="Magalu">Ir para loja</a>
    <div class="price">R$ {price}</div>
    <div class="content-renderer">Cupom WAP20, somente no app.</div>
    <script type="application/ld+json">{json.dumps({'@type':'DiscussionForumPosting','datePublished':'2026-11-27T10:00:00Z'})}</script>'''


class PelandoTests(unittest.TestCase):
    def test_coupon_price_and_conditions(self):
        parsed = pelando.parse_deal(deal(), PRODUCT, URL)
        self.assertEqual(parsed['preco_publicado'], 499.9)
        self.assertEqual(parsed['cupom'], 'WAP20')
        self.assertIn('app', parsed['condicoes'])
        self.assertEqual(parsed['url'], URL)

    def test_expired_wrong_voltage_and_unknown_status_ignored(self):
        for html in (deal(status='expired'), deal(inactive='true'), deal(title='WAP Spot Cleaner W3 220V'),
                     deal(title='WAP Spot Cleaner W3 127/220V'), deal(status='unknown'), deal(title='WAP Spot Cleaner W3')):
            self.assertIsNone(pelando.parse_deal(html, PRODUCT, URL))

    def test_integer_brazilian_price(self):
        self.assertEqual(pelando.parse_deal(deal(price='4.499'), PRODUCT, URL)['preco_publicado'], 4499)

    def test_no_repeated_offer_and_update_coupon(self):
        p = {**copy.deepcopy(PRODUCT), 'pelando':True}
        ps = {}
        state = {'pendentes':{}}
        d = pelando.parse_deal(deal(), p, URL)
        with patch.object(pelando,'scan',return_value=[d]), patch('monitor.report'):
            pelando.update(p, ps, state, 'wap:hash', '2026-11-27T11:00:00+00:00')
            self.assertEqual(len(state['pendentes']),1)
            state['pendentes'].clear()
            pelando.update(p, ps, state, 'wap:hash', '2026-11-27T11:15:00+00:00')
            self.assertFalse(state['pendentes'])
            d['cupom']='WAP30'
            pelando.update(p, ps, state, 'wap:hash', '2026-11-27T11:30:00+00:00')
            self.assertEqual(len(state['pendentes']),1)

    def test_expired_removed_from_pending(self):
        p = copy.deepcopy(PRODUCT)
        s = {'pendentes':{}}
        ps = {}
        d = pelando.parse_deal(deal(),p,URL)
        with patch.object(pelando,'scan',return_value=[d]),patch('monitor.report'):
            pelando.update(p,ps,s,'wap:hash','2026-11-27T11:00:00+00:00')
        with patch.object(pelando,'scan',return_value=[]),patch('monitor.report'):
            pelando.update(p,ps,s,'wap:hash','2026-11-27T11:15:00+00:00')
        self.assertFalse(s['pendentes'])

    def test_search_skips_inactive_and_external_links(self):
        html = '''<title>Wap - Resultado de busca | Pelando</title><h1>Wap</h1>
        <h3><a href="/d/active">WAP</a></h3>
        <h3><a href="/d/expired" data-inactive="true">WAP</a></h3>
        <h3><a href="https://evil.com/d/wap">WAP</a></h3>'''
        self.assertEqual(len(pelando.candidates(html, 'https://www.pelando.com.br/')),1)


if __name__=='__main__':
    unittest.main()
