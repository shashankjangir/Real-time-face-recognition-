"""Every row of the mess rule table, for every way in."""
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from src import config
from src.database import DatabaseManager
from src.people import PersonError
from helpers import memory_db

DAY = datetime(2027, 1, 5)


def at(clock, day=DAY):
    hour, minute, *second = map(int, clock.split(':'))
    return day.replace(hour=hour, minute=minute, second=second[0] if second else 0)


class MealTests(unittest.TestCase):
    def setUp(self):
        self.db = memory_db(self)
        self.meals = self.db.meals
        self.asha = self.db.people.add('Asha', 'A1')

    def check(self, clock, method='face', person=None, day=DAY, **options):
        return self.meals.check_in(person or self.asha, method, at(clock, day), username='helper' if method == 'staff' else None, **options)

    def rows(self, table):
        with self.db.pool.get_connection() as conn:
            return [dict(row) for row in conn.execute(f'SELECT * FROM {table}')]

    def test_meal_then_repeat_for_every_way_in(self):
        for method in ('face', 'pin', 'staff'):
            for other in ('face', 'pin', 'staff'):
                person = self.db.people.add('Test', f'{method}-{other}')
                first, second = self.check('12:30', method, person), self.check('13:00', other, person)
                self.assertEqual((first.code, first.opens, first.message), ('meal', True, 'Lunch counted'))
                self.assertEqual((second.code, second.opens, second.record_id), ('repeat', True, None))
        self.assertEqual(self.meals.today(DAY)['counts']['lunch'], 9)

    def test_snacks_are_free_for_everyone_and_never_a_meal(self):
        away = self.db.people.add('Away', 'A2')
        self.meals.add_rebate(away, '2027-01-04', '2027-01-12', 'Vacation', 'boss')
        for person in (self.asha, away, self.asha):
            result = self.check('17:30', person=person)
            self.assertEqual((result.code, result.opens, result.record_id), ('snacks', True, None))
        self.meals.snack_visitor(at('17:40'))
        self.meals.snack_visitor(at('17:41'))
        today = self.meals.today(DAY)
        self.assertEqual((today['snacks'], today['counts']), (4, dict(breakfast=0, lunch=0, dinner=0)))
        self.assertEqual(self.check('19:30').code, 'meal')
        for clock in ('16:59', '18:00', '12:30'):
            with self.assertRaises(PersonError):
                self.meals.snack_visitor(at(clock))
        with self.assertRaisesRegex(PersonError, 'no coupon'):
            self.meals.guest('helper', at('17:30'))
        self.assertTrue(self.db.people.delete(self.db.people.add('Gone', 'G1')))

    def test_times_saved_before_snacks_existed_still_work(self):
        self.meals.save_setting('meal_times', dict(breakfast=['07:00', '09:00'], lunch=['12:00', '14:00'], dinner=['20:00', '22:00']))
        self.assertEqual(self.meals.times()['snacks'], ('17:00', '18:00'))

    def test_exact_start_and_end(self):
        for clock, code in (('07:29:59', None), ('07:30:00', 'meal'), ('09:29:59', 'repeat'), ('09:30:00', None),
                            ('12:00', 'meal'), ('14:30', None), ('19:30', 'meal'), ('21:30', None), ('00:00', None)):
            with self.subTest(clock=clock):
                if code:
                    self.assertEqual(self.check(clock).code, code)
                else:
                    self.refused(clock)
        self.assertEqual(self.check('07:30', day=DAY + timedelta(days=1)).code, 'meal')

    def refused(self, clock, method='face', **options):
        with self.assertRaisesRegex(PersonError, 'The mess is closed') as caught:
            self.check(clock, method, **options)
        return str(caught.exception)

    def test_nobody_checks_in_while_the_mess_is_closed(self):
        self.meals.add_rebate(self.db.people.add('Away', 'A2'), '2027-01-04', '2027-01-12', 'Vacation', 'boss')
        for person in (self.asha, 2):
            for method in ('face', 'pin', 'staff'):
                self.assertIn('Snacks from 17:00', self.refused('16:00', method, person=person, photo=b'jpeg'))
        self.assertIn('Breakfast from 07:30', self.refused('23:00'))
        for table in ('meal_records', 'attempts', 'access_log'):
            self.assertEqual(self.rows(table), [], table)

    def test_rebate_blocks_everything(self):
        self.meals.add_rebate(self.asha, '2027-01-04', '2027-01-12', 'Vacation', 'boss')
        for method in ('face', 'pin', 'staff'):
            for clock in ('12:30', '20:00'):
                result = self.check(clock, method, photo=b'jpeg')
                self.assertEqual((result.code, result.opens, result.message), ('rebate', False, 'Rebate active until 12 Jan'))
        self.assertEqual({row['reason'] for row in self.rows('attempts')}, {'rebate'})
        self.assertEqual(self.check('12:30', day=datetime(2027, 1, 12)).code, 'rebate')
        self.assertEqual(self.check('12:30', day=datetime(2027, 1, 13)).code, 'meal')

    def test_closed_account_comes_before_rebate(self):
        self.meals.add_rebate(self.asha, '2027-01-04', '2027-01-12', 'Vacation', 'boss')
        self.db.people.close(self.asha)
        self.assertEqual(self.check('12:30').code, 'closed')

    def test_two_check_ins_at_the_same_instant_count_one_meal(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.db = DatabaseManager(str(Path(folder) / 'faces.db'))
        self.addCleanup(self.db.close)
        self.meals, person = self.db.meals, self.db.people.add('Asha', 'A1')
        with ThreadPoolExecutor(4) as pool:
            codes = list(pool.map(lambda _: self.check('12:30', person=person).code, range(12)))
        self.assertEqual((codes.count('meal'), codes.count('repeat')), (1, 11))
        with self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as conn:
            conn.execute("INSERT INTO meal_records (person_id, day, meal, method, taken_at) VALUES (?, '2027-01-05', 'lunch', 'face', '')", (person,))

    def test_failed_save_counts_nothing(self):
        with self.db.pool.get_connection() as conn:
            conn.execute("CREATE TRIGGER full BEFORE INSERT ON access_log BEGIN SELECT RAISE(ABORT, 'disk full'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.check('12:30')
        self.assertEqual(self.rows('meal_records'), [])

    def test_changing_times_keeps_past_meals(self):
        self.check('12:30')
        self.meals.set_times(dict(breakfast=['07:00', '09:00'], lunch=['13:00', '15:00'], snacks=['17:00', '18:00'], dinner=['20:00', '22:00']))
        self.refused('12:30')
        self.assertEqual(self.check('13:30').code, 'repeat')
        for bad in (dict(lunch=['14:00', '13:00']), dict(lunch=['08:00', '15:00']), dict(lunch=['25:00', '26:00']), dict(lunch=['1', '2']), dict(lunch=None)):
            with self.assertRaises(PersonError):
                self.meals.set_times({**self.meals.times(), **bad})
        with self.assertRaises(PersonError):
            self.meals.set_times({'lunch': ['12:00', '13:00']})

    def test_not_this_person_frees_the_meal_for_the_real_one(self):
        record = self.check('12:30', photo=b'jpeg').record_id
        with self.assertRaisesRegex(PersonError, "Only today's"):
            self.meals.not_this_person(record, 'helper', at('12:31', DAY + timedelta(days=1)))
        self.meals.not_this_person(record, 'helper', at('12:31'))
        self.assertEqual([(row['reason'], row['jpeg']) for row in self.rows('attempts')], [('not_this_person', b'jpeg')])
        self.assertEqual(self.check('12:32').code, 'meal')
        self.assertEqual(len(self.rows('meal_records')), 2, 'the cancelled record must stay visible')
        with self.assertRaisesRegex(PersonError, 'already cancelled'):
            self.meals.not_this_person(record, 'helper', at('12:33'))

    def test_corrections_need_reasons_and_leave_a_trail(self):
        now = at('22:00')
        fix = lambda **change: self.meals.correct(self.asha, *(change.get(key, default) for key, default in
            (('day', '2027-01-04'), ('meal', 'lunch'), ('change', 'add'), ('reason', 'Power cut'))), 'boss', now)
        fix()
        for bad in (dict(), dict(reason=' '), dict(day='2027-01-06'), dict(day='soon'), dict(meal='tea'), dict(change='remove', meal='dinner')):
            with self.subTest(bad=bad), self.assertRaises(PersonError):
                fix(**bad)
        fix(change='remove', reason='Was absent')
        self.assertEqual([(row['change'], row['username'], row['reason']) for row in self.rows('meal_corrections')],
                         [('add', 'boss', 'Power cut'), ('remove', 'boss', 'Was absent')])
        self.meals.add_rebate(self.asha, '2027-01-04', '2027-01-04', 'Vacation', 'boss')
        with self.assertRaisesRegex(PersonError, 'on rebate'):
            fix()

    def test_rebate_rules(self):
        add = lambda first, last, reason='Vacation': self.meals.add_rebate(self.asha, first, last, reason, 'boss')
        self.check('12:30')
        for first, last in (('2027-01-05', '2027-01-08'), ('2027-01-08', '2027-01-07'), ('x', '2027-01-07'), ('2027-01-06', '2029-01-07')):
            with self.assertRaises(PersonError):
                add(first, last)
        rebate = add('2027-01-06', '2027-01-10')
        with self.assertRaisesRegex(PersonError, 'overlaps'):
            add('2027-01-10', '2027-01-12')
        self.meals.end_rebate(rebate, 'boss', datetime(2027, 1, 8))
        self.assertEqual(self.meals.rebates(self.asha)[0]['last_day'], '2027-01-07')
        self.assertEqual(self.check('12:30', day=datetime(2027, 1, 8)).code, 'meal')
        with self.assertRaisesRegex(PersonError, 'already over'):
            self.meals.end_rebate(rebate, 'boss', datetime(2027, 1, 8))
        future = add('2027-02-01', '2027-02-05')
        self.meals.end_rebate(future, 'boss', datetime(2027, 1, 8))
        self.assertEqual(len(self.meals.rebates(self.asha)), 1)

    def test_people_with_meals_cannot_be_deleted_only_closed(self):
        self.check('12:30', photo=b'jpeg')
        with self.assertRaisesRegex(PersonError, 'Close the account'):
            self.db.people.delete(self.asha)
        self.assertTrue(self.db.people.close(self.asha))
        self.assertEqual((len(self.rows('meal_records')), self.rows('meal_photos')), (1, []))

    def test_old_photos_are_cleared(self):
        self.check('12:30', photo=b'jpeg')
        self.meals.save_attempt('not_recognised', b'jpeg', moment=at('12:30'))
        clear = lambda days: self.meals.clear_old_photos(config.MEAL_PHOTO_DAYS, config.ATTEMPT_DAYS, at('12:31') + timedelta(days=days))
        clear(6)
        self.assertEqual((len(self.rows('meal_photos')), len(self.rows('attempts'))), (1, 1))
        clear(7)
        self.assertEqual((len(self.rows('meal_photos')), len(self.rows('attempts'))), (0, 1))
        clear(30)
        self.assertEqual((len(self.rows('attempts')), len(self.rows('meal_records'))), (0, 1))

    def test_clock_that_went_back_is_reported(self):
        self.check('12:30')
        self.assertIsNone(self.meals.clock_problem(at('12:30')))
        self.assertIn('Set the right time', self.meals.clock_problem(datetime(2026, 1, 1)))


if __name__ == '__main__':
    unittest.main()
