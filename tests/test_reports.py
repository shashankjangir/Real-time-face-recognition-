"""Files, fees, backups and closing a semester, checked against months worked out by hand."""
import importlib
import io
import tempfile
import unittest
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np
from openpyxl import load_workbook

from src import auth, config, housekeeping, reports
from src.fees import calculate, read_amount
from src.people import PersonError
from src.database import DatabaseManager
from helpers import memory_db, sign_in

web = importlib.import_module('src.app')
JAN = date(2027, 1, 1)
RATES = dict(valid_from='2026-12-01', breakfast='30', lunch='50.50', dinner='60', fixed_monthly='500', old_daily='120')


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.db = memory_db(self)
        self.asha = self.person('Asha', 'A1')

    def person(self, name, roll, joined='2026-12-20'):
        person = self.db.people.add(name, roll)
        with self.db.transaction() as conn:
            conn.execute('UPDATE people SET created_at = ? WHERE id = ?', (joined, person))
        return person

    def eat(self, day, *clocks, person=None, method='face', **options):
        for clock in clocks:
            hour, minute = map(int, clock.split(':'))
            self.db.meals.check_in(person or self.asha, method, datetime(2027, 1, day, hour, minute), username='helper', **options)

    def spend_coupons(self, day):
        self.db.coupons.add_item('Extra messing', '60')
        self.db.coupons.add_booklet(self.asha, 'helper')
        self.db.coupons.spend(self.asha, 1, 2, 'helper')
        with self.db.transaction() as conn:
            conn.execute("UPDATE coupon_entries SET created_at = ? || 'T13:00:00'", (day,))

    def test_coupons_have_their_own_sheet_and_do_not_change_fees(self):
        self.db.fees.add_rate(RATES, 'boss')
        before = self.january().fee
        self.spend_coupons('2027-01-05')
        person = self.january()
        self.assertEqual(person.fee, before)
        rows = [[cell.value for cell in row] for row in load_workbook(io.BytesIO(reports.workbook(person, JAN, JAN)))['Coupons']]
        self.assertEqual([row[1:4] for row in rows[1:3]], [['13:00', 'Coupon booklet', 500], ['13:00', 'Extra messing x 2', -120]])
        self.assertEqual(rows[-1][3], 380)

    def january(self, today=date(2027, 2, 3), person=None):
        return next(reports.load(self.db, JAN, JAN, person or self.asha, today))

    def sheet(self, person):
        return [[cell.value for cell in row] for row in load_workbook(io.BytesIO(reports.workbook(person, JAN, JAN))).active]

    def test_a_month_worked_out_by_hand(self):
        self.db.fees.add_rate(RATES, 'boss')
        self.eat(5, '08:12', '12:41')
        self.eat(6, '08:00', '12:30', '20:10')
        self.eat(13, '08:05', '17:20')
        self.db.meals.add_rebate(self.asha, '2027-01-20', '2027-02-02', 'Vacation', 'boss')
        self.db.meals.correct(self.asha, '2027-01-13', 'dinner', 'add', 'Station was off', 'boss', datetime(2027, 1, 14))
        person = self.january()
        self.assertEqual((person.counts, len(person.days), len(person.rebate)),
                         (dict(breakfast=3, lunch=2, dinner=2), 31, 12))
        self.assertEqual(person.fee.new, 500_00 + 3 * 30_00 + 2 * 50_50 + 2 * 60_00)
        self.assertEqual(person.fee.old, 19 * 120_00)
        rows = {row[0].date() if isinstance(row[0], datetime) else row[0]: row for row in self.sheet(person)}
        self.assertEqual(rows[date(2027, 1, 5)][1:4], ['08:12', '12:41', '-'])
        self.assertEqual(rows[date(2027, 1, 13)][1:6], ['08:05', '-', 'Yes (corrected)', '17:20', 'Dinner added by boss: Station was off'])
        self.assertEqual(rows[date(2027, 1, 21)][1:4], ['Rebate', 'Rebate', 'Rebate'])
        self.assertIn('Rebate 20 Jan to 2 Feb: Vacation', rows[date(2027, 1, 21)][5])
        self.assertEqual(rows['Total'][1:5], [3, 2, 2, 1])
        self.assertEqual((rows['Fee, rupees'][1], rows['Old rule would be'][1]), (811.0, 2280.0))
        self.assertEqual(sum(isinstance(row[0], datetime) for row in self.sheet(person)), 31, 'every day must appear')

    def test_no_amount_without_a_rate(self):
        self.eat(5, '12:30')
        self.assertIsNone(self.january().fee.new)
        self.assertIn(['Fee', 'No rate entered for this period'], [row[:2] for row in self.sheet(self.january())])
        self.db.fees.add_rate({**RATES, 'valid_from': '2027-01-10', 'old_daily': ''}, 'boss')
        self.assertIsNone(self.january().fee.new, 'part of the month still has no rate')
        self.db.fees.add_rate({**RATES, 'old_daily': ''}, 'boss')
        fee = self.january().fee
        self.assertEqual((fee.new, fee.old), (550_50, None))

    def test_rates_change_from_their_day(self):
        self.db.fees.add_rate(RATES, 'boss')
        self.db.fees.add_rate({**RATES, 'valid_from': '2027-01-10', 'lunch': '70', 'fixed_monthly': '900'}, 'boss')
        self.eat(9, '12:30')
        self.eat(10, '12:30')
        self.assertEqual(self.january().fee.new, 500_00 + 50_50 + 70_00)

    def test_days_before_joining_after_leaving_and_in_the_future(self):
        late = self.person('Late', 'L1', '2027-01-25')
        self.assertEqual(len(self.january(person=late).days), 7)
        self.assertEqual(len(self.january(date(2027, 1, 27), late).days), 3)
        self.db.people.close(late)
        with self.db.transaction() as conn:
            conn.execute("UPDATE people SET closed_at = '2027-01-28T10:00:00' WHERE id = ?", (late,))
        self.assertEqual(len(self.january(person=late).days), 4)
        self.db.meals.correct(late, '2027-01-24', 'lunch', 'add', 'Paper list', 'boss', datetime(2027, 1, 28))
        self.assertEqual(self.january(person=late).counts['lunch'], 1)

    def test_calculation_edges(self):
        self.assertEqual(calculate([], set(), set(), []).new, 0)
        for text, paise in (('45', 4500), ('45.5', 4550), (' 0 ', 0), (45.05, 4505)):
            self.assertEqual(read_amount(text, 'x'), paise)
        for bad in ('-1', '1.005', 'abc', '', None, 'nan', 'inf', '1e9'):
            with self.assertRaises(PersonError):
                read_amount(bad, 'x')

    def test_names_cannot_become_formulas(self):
        evil = self.person('=1+1', 'E1')
        self.db.meals.add_rebate(evil, '2027-01-01', '2027-01-02', '=cmd()', 'boss')
        book = load_workbook(io.BytesIO(reports.workbook(self.january(person=evil), JAN, JAN)))
        self.assertEqual({cell.data_type for row in book.active for cell in row if isinstance(cell.value, str)}, {'s'})
        self.assertEqual(book.active['A1'].value, '=1+1')

    def test_zip_has_everyone_and_a_matching_summary(self):
        self.db.fees.add_rate(RATES, 'boss')
        self.person('Asha', 'A2')
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO people (name, created_at) VALUES ('Old', '2026-12-01')")
        self.eat(5, '12:30')
        self.spend_coupons('2027-01-05')
        for hour in (13, 13, 20):
            self.db.meals.guest('helper', datetime(2027, 1, 5, hour))
        output = io.BytesIO()
        self.assertEqual(reports.everyone(self.db, JAN, JAN, output, date(2027, 2, 3)), 3)
        archive = zipfile.ZipFile(output)
        self.assertEqual(sorted(archive.namelist()), ['meals-A1-2027-01.xlsx', 'meals-A2-2027-01.xlsx', 'meals-person-3-2027-01.xlsx', 'summary.xlsx'])
        rows = [[cell.value for cell in row] for row in load_workbook(archive.open('summary.xlsx'))['Summary']]
        self.assertEqual(rows[1][:11], ['A1', 'Asha', 'active', 31, 0, 0, 1, 0, 550.5, 3720, -3169.5])
        self.assertEqual(rows[1][11:], [0, 380])
        guests = [[cell.value for cell in row] for row in load_workbook(archive.open('summary.xlsx'))['Guests']]
        self.assertEqual((guests[1][1:], guests[2]), ([0, 2, 1], ['Total', 0, 2, 1]))

    def test_semester_closes_only_with_a_current_export(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(config, 'ENCODINGS_FILE', str(folder / 'old')))
        self.db = DatabaseManager(str(folder / 'faces.db'))
        self.addCleanup(self.db.close)
        self.asha = self.person('Asha Marker', 'A1')
        vector = np.random.RandomState(5).randn(512)
        self.db.people.add_face(self.asha, vector, photo=b'enrolled-photo-bytes')
        self.eat(5, '12:30', photo=b'meal-photo-bytes')
        self.db.accounts.add('boss', 'a long test phrase', 'admin')
        self.db.fees.add_rate(RATES, 'boss')
        with self.assertRaisesRegex(PersonError, 'Export the semester'):
            reports.close_semester(self.db)
        output = io.BytesIO()
        reports.export_semester(self.db, output, date(2027, 7, 10))
        self.assertIn('meals-A1-2027-01-to-2027-07.xlsx', zipfile.ZipFile(output).namelist())
        self.assertTrue(reports.semester(self.db, date(2027, 7, 10))['due'])
        self.eat(6, '12:30')
        self.assertFalse(reports.semester(self.db)['exported'])
        with self.assertRaisesRegex(PersonError, 'Something changed'):
            reports.close_semester(self.db)
        reports.export_semester(self.db, io.BytesIO(), date(2027, 7, 10))
        self.db.meals.guest('helper', datetime(2027, 1, 6, 13))
        with self.assertRaisesRegex(PersonError, 'Something changed'):
            reports.close_semester(self.db)
        reports.export_semester(self.db, io.BytesIO(), date(2027, 7, 10))
        reports.close_semester(self.db)
        self.assertEqual(self.db.meals.today(datetime(2027, 1, 6))['guests'], 0)
        self.assertEqual((self.db.people.search()[1], self.db.get_recent_logs()), (0, []))
        self.assertTrue(self.db.accounts.exist())
        self.assertEqual(len(self.db.fees.rates()), 1)
        for path in folder.iterdir():
            for secret in (b'Asha Marker', b'enrolled-photo-bytes', b'meal-photo-bytes', (vector / np.linalg.norm(vector)).tobytes()):
                self.assertNotIn(secret, path.read_bytes(), path.name)

    def test_daily_backup_is_complete_and_limited(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.object(config, 'BACKUP_DIR', str(folder)), patch.object(config, 'BACKUPS_KEPT', 3):
            self.assertIsNotNone(housekeeping.daily_backup(self.db, JAN))
            self.assertIsNone(housekeeping.daily_backup(self.db, JAN), 'one copy per day is enough')
            (folder / 'my-notes.db').write_text('keep')
            for day in range(1, 6):
                housekeeping.daily_backup(self.db, JAN + timedelta(days=day))
        self.assertEqual(sorted(path.name for path in folder.iterdir()), ['my-notes.db', 'station-20270104.db', 'station-20270105.db', 'station-20270106.db'])
        copy = DatabaseManager(str(folder / 'station-20270106.db'))
        self.assertEqual(copy.people.search()[1], 1)
        copy.close()


class ReportPageTests(unittest.TestCase):
    def setUp(self):
        self.db = memory_db(self)
        self.enterContext(patch.object(web, 'get_db_manager', return_value=self.db))
        self.enterContext(patch.object(web, 'coordinator', None))
        self.enterContext(patch.object(web, 'recognition_engine', None))
        self.enterContext(patch.object(auth, 'limiter', auth.LoginLimiter()))
        self.client = web.app.test_client()
        sign_in(self.client, self.db, username='boss')
        self.asha = self.db.people.add('Asha', 'A1')

    def test_admin_flow(self):
        month = f'{date.today():%Y-%m}'
        self.assertEqual(self.client.get('/settings').status_code, 200)
        self.assertEqual(self.client.post(f'/api/people/{self.asha}/corrections', json=dict(day=date.today().isoformat(), meal='lunch', change='add', reason='Paper list')).status_code, 200)
        data = self.client.get(f'/api/people/{self.asha}/meals').get_json()
        self.assertEqual((data['counts']['lunch'], data['days'][0]['lunch']), (1, 'Yes (corrected)'))
        response = self.client.get(f'/api/people/{self.asha}/file?from={month}')
        self.assertIn(f'meals-A1-{month}.xlsx', response.headers['Content-Disposition'])
        self.assertEqual(self.client.get(f'/api/reports/month?month={month}').data[:2], b'PK')
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        self.assertEqual(self.client.post(f'/api/people/{self.asha}/rebates', json=dict(first_day=tomorrow, last_day=tomorrow, reason='Vacation')).status_code, 201)
        rebate = self.client.get(f'/api/people/{self.asha}/meals').get_json()['rebates'][0]
        self.assertEqual(self.client.post(f"/api/rebates/{rebate['id']}/end").status_code, 200)
        self.assertEqual(self.client.delete(f'/api/people/{self.asha}').status_code, 400)
        for url in ('/api/reports/month?month=x', f'/api/people/{self.asha}/file?from=2020-01', f'/api/people/{self.asha}/file?from={month}&to=2019-01'):
            self.assertEqual(self.client.get(url).status_code, 400)

    def test_closing_needs_the_words_the_password_and_an_export(self):
        user = self.client.get('/api/accounts').get_json()['you']
        self.db.accounts.set_password(user, 'a long test phrase')
        self.client.set_cookie(auth.COOKIE, self.db.accounts.start_login(user))
        self.db.meals.correct(self.asha, date.today().isoformat(), 'lunch', 'add', 'Paper list', 'boss')
        close = lambda confirm='CLOSE SEMESTER', password='a long test phrase': self.client.post('/api/semester/close', json=dict(confirm=confirm, password=password)).status_code
        self.assertEqual(close(), 400)
        self.assertEqual(self.client.get('/api/semester/export').data[:2], b'PK')
        self.assertEqual((close('yes'), close(password='wrong')), (400, 400))
        self.assertEqual(self.db.people.search()[1], 1)
        self.assertEqual(close(), 200)
        self.assertEqual(self.db.people.search()[1], 0)


if __name__ == '__main__':
    unittest.main()
