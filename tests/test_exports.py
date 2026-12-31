"""CSV exports stay in memory, are safe in spreadsheets, and reject bad query values."""
import csv
import importlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.database import DatabaseManager
from helpers import sign_in

web = importlib.import_module('src.app')


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = DatabaseManager(':memory:')
        self.addCleanup(self.db.close)
        self.enterContext(patch.object(web.config, 'REPORTS_DIR', self.root))
        self.enterContext(patch.object(web, 'get_db_manager', return_value=self.db))
        self.enterContext(patch.object(web, 'initialize_pipeline'))
        self.enterContext(patch.object(web, 'db_manager', self.db))
        self.client = web.app.test_client()
        sign_in(self.client, self.db)

    def files(self):
        return [path for path in self.root.rglob('*') if path.is_file()]

    def test_export_never_writes_a_file_whatever_the_name(self):
        for name in ('Alice', 'a/b', 'x/../../escaped', '..\\..\\escaped', 'C:evil', 'nul\x00byte'):
            with self.subTest(name=name):
                response = self.client.get('/api/csv', query_string={'name': name})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self.files(), [])

    def test_formulas_are_exported_as_text(self):
        names = ['=1+1', '+1', '-1', '@SUM(A1)', '\t=1', ' =1']
        for index, name in enumerate(names):
            self.db.log_recognition(None, name, 0.0, action_detail='=2+2', event_key=str(index))
        rows = list(csv.reader(io.StringIO(self.client.get('/api/csv').get_data(as_text=True))))
        data = rows[rows.index(next(row for row in rows if row[:1] == ['Timestamp'])) + 1:]
        self.assertEqual({row[1] for row in data}, {"'" + name for name in names})
        self.assertEqual({row[10] for row in data}, {"'=2+2"})
        filtered = self.client.get('/api/csv', query_string={'name': '=1+1'}).get_data(as_text=True)
        self.assertIn("# Person Filter,'=1+1", filtered)

    def test_ordinary_names_are_unchanged(self):
        self.db.log_recognition(None, "Anne-Marie O'Neil", 0.5)
        self.assertIn(b"Anne-Marie O'Neil", self.client.get('/api/csv').data)

    def test_out_of_range_values_are_rejected(self):
        for url in ('/api/logs?hours={}', '/api/csv?hours={}'):
            for value in ('0', '-1', '8785', '99999999999', 'abc', ''):
                with self.subTest(url=url, value=value):
                    response = self.client.get(url.format(value))
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.get_json()['status'], 'error')
        for value in ('0', '-1', '501', 'abc'):
            with self.subTest(limit=value):
                self.assertEqual(self.client.get('/api/logs?limit=' + value).status_code, 400)

    def test_history_filters_and_pages_without_a_camera(self):
        web.initialize_pipeline.side_effect = RuntimeError('camera lost')
        for index in range(5):
            self.db.log_recognition(None, f'Asha_{index}' if index % 2 else 'Bala', 0.5, decision='allow' if index % 2 else 'deny', event_key=str(index))
        get = lambda **query: [log['name'] for log in self.client.get('/api/logs', query_string=query).get_json()['logs']]
        self.assertEqual(get(q='asha_'), ['Asha_3', 'Asha_1'])
        self.assertEqual(get(q='%'), [])
        self.assertEqual(get(decision='deny'), ['Bala'] * 3)
        self.assertEqual(get(limit=2) + get(limit=2, offset=2) + get(limit=2, offset=4), get())
        for bad in ('decision=maybe', 'offset=-1', 'offset=x'):
            self.assertEqual(self.client.get('/api/logs?' + bad).status_code, 400)
        self.assertEqual(self.client.get('/api/csv').status_code, 200)

    def test_limits_themselves_are_accepted(self):
        for index in range(3):
            self.db.log_recognition(None, 'Unknown', 0.0, event_key=str(index))
        self.assertEqual(self.client.get('/api/logs?limit=2').get_json()['count'], 2)
        self.assertEqual(self.client.get('/api/logs?limit=500&hours=8784').get_json()['count'], 3)
        self.assertEqual(self.client.get('/api/csv?hours=8784').status_code, 200)


if __name__ == '__main__':
    unittest.main()
