"""People with roll numbers, several faces and PINs."""
import csv
import io
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import numpy as np
from openpyxl import Workbook

from src import config, people_import
from src.database import DatabaseManager
from src.people import PersonError, PinLocked
from src.recognition_engine import RecognitionEngine
from src.utils import ReportGenerator
from helpers import memory_db


def turned(vector, distance, axis):
    """A face at the given cosine distance from vector, in its own direction."""
    result = vector * (1 - distance)
    result[axis] = np.sqrt(1 - (1 - distance) ** 2)
    return result


class PeopleTests(unittest.TestCase):
    def setUp(self):
        self.db = memory_db(self)
        self.people = self.db.people
        self.face = np.eye(512)[0]

    def test_two_people_with_the_same_name_stay_separate(self):
        faces = np.eye(512)[:2]
        ids = [self.people.add('Rahul Kumar', roll) for roll in ('2021CS101', '2021EE202')]
        for person, face in zip(ids, faces):
            self.people.add_face(person, face)
        engine = RecognitionEngine(self.db)
        for person, face in zip(ids, faces):
            self.assertEqual(engine.match_embedding(face)[1::3], ('Rahul Kumar', person))
            self.db.log_recognition(person, 'Rahul Kumar', .9)
        self.assertEqual({log['roll_number'] for log in self.db.get_recent_logs(name='Rahul Kumar')}, {'2021CS101', '2021EE202'})
        self.assertEqual([log['identity_id'] for log in self.db.get_recent_logs(name='2021ee202')], [ids[1]])
        self.assertEqual(self.db.get_statistics()['unique_identities'], 2)
        self.assertIn('2021EE202', ReportGenerator(self.db).generate_access_log_csv())

    def test_roll_numbers_are_tidied_and_unique(self):
        first = self.people.add('Alice', ' 2021 cs 101 ')
        self.assertEqual(self.people.get(first)['roll_number'], '2021CS101')
        second = self.people.add('Bob', '2021CS102')
        for attempt in (lambda: self.people.add('Bob', '2021cs101'), lambda: self.people.update(second, 'Bob', '2021CS101')):
            with self.assertRaisesRegex(PersonError, 'already used'):
                attempt()
        for roll in ('', '../x', 'a/b', 'x' * 33, None, 5):
            with self.assertRaises(PersonError):
                self.people.add('Carol', roll)
        for name in ('', '  ', 'Unknown', 'SYSTEM', 'a\x00b', 'x' * 121, None):
            with self.assertRaises(PersonError):
                self.people.add(name, 'R1')

    def test_several_faces_of_one_person_do_not_compete(self):
        alice = self.people.add('Alice', 'A1')
        for vector in (self.face, turned(self.face, .005, 1), turned(self.face, .15, 2)):
            self.people.add_face(alice, vector)
        engine = RecognitionEngine(self.db)
        self.assertEqual(engine.known_names, ['Alice'])
        self.assertTrue(engine.match_embedding(self.face)[0])
        self.assertTrue(engine.match_embedding(turned(self.face, .15, 2))[0], 'glasses capture was ignored')
        # A different person just as close still blocks the match.
        self.people.add_face(self.people.add('Bob', 'B1'), turned(self.face, .01, 3))
        engine.reload_identities()
        self.assertFalse(engine.match_embedding(self.face)[0])

    def test_warnings(self):
        alice, bob = self.people.add('Alice', 'A1'), self.people.add('Bob', 'B1')
        self.assertEqual(self.people.face_warnings(alice, self.face), [])
        self.people.add_face(alice, self.face)
        self.assertEqual(self.people.face_warnings(alice, turned(self.face, .02, 1)), [])
        self.assertIn('earlier photos', self.people.face_warnings(alice, turned(self.face, .7, 1))[0][0])
        self.assertIn('Alice (A1)', self.people.face_warnings(bob, turned(self.face, .6, 1))[0][0])
        self.assertEqual(self.people.face_warnings(bob, turned(self.face, .7, 1)), [])

    def test_search_pages_and_filters(self):
        for number in range(60):
            self.people.add(f'Person {number:02d}', f'R{number:02d}')
        self.people.add('100% Sure', 'X_1')
        self.people.close(self.people.by_roll('R05')['id'])
        rows, total = self.people.search('person', limit=50)
        self.assertEqual((len(rows), total), (50, 60))
        self.assertEqual(len(self.people.search('person', limit=50, offset=50)[0]), 10)
        self.assertEqual([row['name'] for row in self.people.search('%')[0]], ['100% Sure'])
        self.assertEqual([row['name'] for row in self.people.search('_')[0]], ['100% Sure'])
        self.assertEqual(self.people.search('r05')[1], 1)
        self.assertEqual(self.people.search(show='closed')[1], 1)
        self.assertEqual(self.people.search(show='no_face')[1], 60)
        self.assertEqual(self.people.search(show='no_roll')[1], 0)

    def test_pin_rules_and_lock(self):
        alice = self.people.add('Alice', 'A1')
        for pin in ('123', '12345', 'abcd', '1111', '1234', '١٢٣٥', None, 4826):
            with self.assertRaises(PersonError):
                self.people.set_pin(alice, pin)
        self.assertIsNone(self.people.check_pin('A1', '4826'))
        self.people.set_pin(alice, '4826')
        with self.db.pool.get_connection() as conn:
            self.assertNotIn('4826', conn.execute('SELECT pin_hash FROM people').fetchone()[0][:12])
        self.assertEqual(self.people.check_pin(' a1 ', '4826')['id'], alice)
        self.assertIsNone(self.people.check_pin('nobody', '4826'))
        for _ in range(config.PIN_MAX_FAILURES - 1):
            self.assertIsNone(self.people.check_pin('A1', '0001'))
        self.assertIsNotNone(self.people.check_pin('A1', '4826'), 'a correct PIN must clear earlier mistakes')
        for _ in range(config.PIN_MAX_FAILURES):
            self.assertIsNone(self.people.check_pin('A1', '0001'))
        with self.assertRaises(PinLocked):
            self.people.check_pin('A1', '4826')
        with patch('src.people.time.time', return_value=__import__('time').time() + config.PIN_LOCK_SECONDS + 1):
            self.assertIsNotNone(self.people.check_pin('A1', '4826'))

    def test_simultaneous_guesses_cannot_beat_the_lock(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        db = DatabaseManager(str(Path(folder) / 'faces.db'))
        self.addCleanup(db.close)
        self.people = db.people
        self.people.set_pin(self.people.add('Alice', 'A1'), '4826')
        def guess(_):
            try:
                return self.people.check_pin('A1', '0001') is None
            except PinLocked:
                return False
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(guess, range(12))), config.PIN_MAX_FAILURES)


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.db = memory_db(self)

    def csv(self, *rows):
        text = io.StringIO()
        csv.writer(text).writerows(rows)
        return text.getvalue().encode()

    def test_preview_saves_nothing_and_explains_each_row(self):
        self.db.people.add('Alice', 'A1')
        self.db.people.add('Bob', 'B1')
        self.db.people.close(self.db.people.add('Closed', 'C1'))
        data = self.csv(['S.No', 'Entry No.', 'Name'], [1, 'a1', 'Alice'], [2, 'B1', 'Robert'], [3, 'D1', 'Dev'],
                        [4, 'd1', 'Dev again'], [5, '', 'No roll'], [6, 'C1', 'Closed'], ['', '', ''], [7, 'E/1', 'Bad'])
        result = people_import.preview(self.db, 'list.csv', data)
        self.assertEqual([row['result'] for row in result['rows']], ['same', 'rename', 'new', 'error', 'error', 'error', 'error'])
        self.assertIn('row 4', result['rows'][3]['message'])
        self.assertEqual(self.db.people.search()[1], 3)
        with self.assertRaisesRegex(PersonError, 'errors first'):
            people_import.save(self.db, 'list.csv', data, result['token'])

    def test_save_matches_the_preview(self):
        self.db.people.add('Bob', 'B1')
        data = self.csv(['Roll Number', 'Name'], ['B1', 'Robert'], ['D1', 'Dev'], ['D2', 'Dev'])
        token = people_import.preview(self.db, 'list.csv', data)['token']
        self.assertEqual(people_import.save(self.db, 'list.csv', data, token)['new'], 2)
        self.assertEqual(self.db.people.by_roll('B1')['name'], 'Robert')
        with self.assertRaisesRegex(PersonError, 'changed since'):
            people_import.save(self.db, 'list.csv', data, token)

    def test_excel_numbers_and_bad_files(self):
        book, output = Workbook(), io.BytesIO()
        for row in (['Name', 'Roll No'], ['Asha', 2021001.0], ['Zoë', '2021CS5']):
            book.active.append(row)
        book.save(output)
        rows = people_import.preview(self.db, 'List.XLSX', output.getvalue())['rows']
        self.assertEqual([(row['roll_number'], row['name']) for row in rows], [('2021001', 'Asha'), ('2021CS5', 'Zoë')])
        for name, data in (('x.xlsx', b'junk'), ('x.pdf', b''), ('x.csv', b''), ('x.csv', b'Name\nAsha\n'), ('x.csv', b'Name,Roll\n')):
            with self.subTest(name=name, data=data), self.assertRaises(PersonError):
                people_import.preview(self.db, name, data)


if __name__ == '__main__':
    unittest.main()
