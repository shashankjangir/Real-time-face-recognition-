"""Prepaid coupons: booklets of 500 rupees, priced items, and a record that always adds up."""
import importlib
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from src.database import DatabaseManager
from src.people import PersonError
from helpers import memory_db, sign_in

web = importlib.import_module('src.app')


class CouponTests(unittest.TestCase):
    def setUp(self):
        self.db = memory_db(self)
        self.coupons = self.db.coupons
        self.asha = self.db.people.add('Asha', 'A1')
        self.coupons.add_item('Samosa', '15')
        self.samosa = self.coupons.items()[0]['id']

    def numbers(self):
        account = self.coupons.account(self.asha)
        return account['balance'], account['spent']

    def test_booklet_spending_and_undo(self):
        self.assertEqual(self.coupons.add_booklet(self.asha, 'helper'), 500_00)
        self.assertEqual(self.coupons.spend(self.asha, self.samosa, 2, 'helper'), 470_00)
        self.assertEqual(self.numbers(), (470_00, 30_00))
        spend, booklet = self.coupons.account(self.asha)['entries']
        with self.assertRaisesRegex(PersonError, 'already spent'):
            self.coupons.undo(booklet['id'], 'helper')
        self.coupons.undo(spend['id'], 'helper')
        self.assertEqual(self.numbers(), (500_00, 0))
        for entry in (spend['id'], self.coupons.account(self.asha)['entries'][0]['id'], 999):
            with self.assertRaises(PersonError):
                self.coupons.undo(entry, 'helper')
        self.coupons.undo(booklet['id'], 'helper')
        self.assertEqual(self.numbers(), (0, 0))
        self.assertEqual(len(self.coupons.account(self.asha)['entries']), 4, 'nothing may disappear from the record')

    def test_only_todays_entries_can_be_undone(self):
        self.coupons.add_booklet(self.asha, 'helper')
        with self.db.transaction() as conn:
            conn.execute("UPDATE coupon_entries SET created_at = '2026-01-01T10:00:00'")
        entry = self.coupons.account(self.asha)['entries'][0]
        self.assertFalse(entry['can_undo'])
        with self.assertRaisesRegex(PersonError, "today's"):
            self.coupons.undo(entry['id'], 'helper')

    def test_balance_never_goes_below_zero(self):
        with self.assertRaisesRegex(PersonError, 'costs 15 and 0 are left'):
            self.coupons.spend(self.asha, self.samosa, 1, 'helper')
        for quantity in (0, -1, 21, 1.5, '2', True, None):
            with self.assertRaises(PersonError):
                self.coupons.spend(self.asha, self.samosa, quantity, 'helper')

    def test_simultaneous_purchases_cannot_overspend(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        db = DatabaseManager(str(Path(folder) / 'faces.db'))
        self.addCleanup(db.close)
        person = db.people.add('Asha', 'A1')
        db.coupons.add_item('Thali', '200')
        db.coupons.add_booklet(person, 'helper')
        def buy(_):
            try:
                return db.coupons.spend(person, 1, 1, 'helper') >= 0
            except PersonError:
                return False
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(buy, range(12))), 2)
        self.assertEqual(db.coupons.account(person)['balance'], 100_00)

    def test_items(self):
        for name, price in (('', '5'), ('x' * 61, '5'), ('Tea', '0'), ('Tea', '501'), ('Tea', 'free'), ('samosa', '20'), (None, '5')):
            with self.subTest(name=name, price=price), self.assertRaises(PersonError):
                self.coupons.add_item(name, price)
        self.coupons.add_booklet(self.asha, 'helper')
        self.coupons.spend(self.asha, self.samosa, 1, 'helper')
        self.coupons.set_on_sale(self.samosa, False)
        with self.assertRaisesRegex(PersonError, 'not on sale'):
            self.coupons.spend(self.asha, self.samosa, 1, 'helper')
        self.coupons.add_item('Samosa', '20')
        self.assertEqual(self.numbers()[1], 15_00, 'a new price must not change past purchases')
        with self.assertRaisesRegex(PersonError, 'another price'):
            self.coupons.set_on_sale(self.samosa, True)

    def test_closed_accounts_and_deletion(self):
        self.coupons.add_booklet(self.asha, 'helper')
        with self.assertRaisesRegex(PersonError, 'coupon records'):
            self.db.people.delete(self.asha)
        self.db.people.close(self.asha)
        with self.assertRaisesRegex(PersonError, 'closed'):
            self.coupons.spend(self.asha, self.samosa, 1, 'helper')
        self.assertEqual(self.numbers(), (500_00, 0))

    def test_staff_sell_and_charge_but_only_admins_set_prices(self):
        self.enterContext(patch.object(web, 'get_db_manager', return_value=self.db))
        client = web.app.test_client()
        sign_in(client, self.db, 'staff', 'helper')
        url = f'/api/people/{self.asha}/coupons'
        self.assertEqual(client.post(url + '/booklet', json={}).get_json()['balance'], 500_00)
        self.assertEqual(client.post(url + '/spend', json=dict(item_id=self.samosa)).get_json()['balance'], 485_00)
        entry = client.get(url).get_json()['entries'][0]
        self.assertEqual((entry['detail'], entry['username'], entry['can_undo']), ('Samosa', 'helper', True))
        self.assertEqual(client.post(f"/api/coupons/{entry['id']}/undo").status_code, 200)
        self.assertEqual(client.post('/api/coupon-items', json=dict(name='Tea', price='10')).status_code, 403)
        sign_in(client, self.db)
        self.assertEqual(client.post('/api/coupon-items', json=dict(name='Tea', price='10')).status_code, 201)
        self.assertEqual(client.patch(f'/api/coupon-items/{self.samosa}', json=dict(active=False)).status_code, 200)
        self.assertEqual([item['name'] for item in client.get(url).get_json()['items']], ['Tea'])


if __name__ == '__main__':
    unittest.main()
