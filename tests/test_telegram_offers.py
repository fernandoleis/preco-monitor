import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_monitor import PRODUCT
import telegram_offers as offers
import telegram_public as public


class TelegramOfferTests(unittest.TestCase):
    def test_total_coupon_installments_and_original_price(self):
        text = 'WAP Extratora SpotCleaner W3 127V\nDe R$ 899,90 por R$ 499,00\n10x R$ 49,90\nCupom:\nWAP20\nFrete R$ 25,00\nhttps://loja.test/wap'
        deal = offers.extract_offer(text, PRODUCT)
        self.assertEqual(deal['preco'], 499)
        self.assertIn('WAP20', deal['cupom'])
        self.assertEqual(deal['links'], ['https://loja.test/wap'])

    def test_model_voltage_missing_price_and_expiration(self):
        for text in ['WAP Spot Cleaner W3 220V R$ 499', 'WAP Spot Cleaner W3 R$ 499',
                     'WAP Spot Cleaner W2 127V R$ 499', 'WAP Spot Cleaner W3 127/220V R$ 499',
                     'WAP Spot Cleaner W3 127V esgotado R$ 499', 'WAP Spot Cleaner W3 127V 10x R$ 49,90',
                     'WAP Spot Cleaner W3 127V cupom R$ 400 de desconto']:
            with self.subTest(text=text):
                self.assertIsNone(offers.extract_offer(text, PRODUCT))

    def test_thousands_and_timestamp(self):
        self.assertEqual(offers.advertised_price('Por R$ 1.499', 300), 1499)
        self.assertTrue(offers.fresh('2026-11-27T10:00:00Z','2026-11-27T11:00:00+00:00'))
        self.assertFalse(offers.fresh('2026-11-25T10:00:00Z','2026-11-27T11:00:00+00:00'))

    def test_same_price_coupon_across_channels_deduplicated(self):
        p = copy.deepcopy(PRODUCT)
        cfg = {'telegram_publico': {'ativo':True,'canais':['canala','canalb']}}
        state = {'produtos':{},'pendentes':{}}
        message = {'texto':'WAP Spot Cleaner W3 110V R$ 499\nCupom WAP20','data':'2026-11-27T10:00:00Z','url':'https://t.me/canala/1','links':[]}
        with patch.object(public,'fetch_channel',return_value=[message]),patch.object(public,'report'):
            public.update(cfg,[p],state,'2026-11-27T11:00:00+00:00')
            self.assertEqual(len(state['pendentes']),1)
            state['pendentes'].clear()
            public.update(cfg,[p],state,'2026-11-27T11:15:00+00:00')
            self.assertFalse(state['pendentes'])
            message['texto'] = message['texto'].replace('WAP20','WAP30')
            public.update(cfg,[p],state,'2026-11-27T11:30:00+00:00')
            self.assertEqual(len(state['pendentes']),1)

    def test_source_failure_after_six_hours_and_recovery(self):
        cfg={'telegram_publico':{'ativo':True,'canais':['canala']}}
        state={'produtos':{},'pendentes':{}}
        with patch.object(public,'fetch_channel',side_effect=ValueError()),patch.object(public,'report'):
            public.update(cfg,[PRODUCT],state,'2026-11-27T04:00:00+00:00')
            self.assertFalse(state['pendentes'])
            public.update(cfg,[PRODUCT],state,'2026-11-27T10:00:00+00:00')
            self.assertEqual(len(state['pendentes']),1)
        with patch.object(public,'fetch_channel',return_value=[]),patch.object(public,'report'):
            public.update(cfg,[PRODUCT],state,'2026-11-27T10:15:00+00:00')
            self.assertFalse(state['pendentes'])


if __name__=='__main__':
    unittest.main()
