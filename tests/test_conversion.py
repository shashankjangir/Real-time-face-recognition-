"""Databases from older versions are backed up, then converted without losing records."""
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import numpy as np

from src import migrations
from src.database import DatabaseManager

OLD_LAYOUT = """
CREATE TABLE identities (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, encoding BLOB NOT NULL,
    enrollment_date TEXT NOT NULL, quality_score REAL DEFAULT 1.0, photo_path TEXT, notes TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE enrollment_history (id INTEGER PRIMARY KEY AUTOINCREMENT, identity_id INTEGER NOT NULL, photo_path TEXT, encoding BLOB NOT NULL,
    quality_score REAL, timestamp TEXT NOT NULL, status TEXT, notes TEXT, FOREIGN KEY (identity_id) REFERENCES identities(id) ON DELETE CASCADE);
CREATE TABLE access_log (id INTEGER PRIMARY KEY AUTOINCREMENT, identity_id INTEGER, name TEXT NOT NULL, timestamp TEXT NOT NULL,
    confidence REAL NOT NULL, frame_id INTEGER, detection_model TEXT DEFAULT 'hog', match_distance REAL, session_id TEXT,
    status TEXT DEFAULT 'verified', FOREIGN KEY (identity_id) REFERENCES identities(id) ON DELETE SET NULL);
CREATE INDEX idx_access_log_timestamp ON access_log(timestamp);
CREATE TABLE sessions (id TEXT PRIMARY KEY, start_time TEXT NOT NULL, end_time TEXT, total_recognitions INTEGER DEFAULT 0,
    unique_identities INTEGER DEFAULT 0, status TEXT DEFAULT 'active');
"""


class ConversionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / 'faces.db'
        self.face = np.ones(128) / np.sqrt(128)
        conn = sqlite3.connect(self.path)
        conn.executescript(OLD_LAYOUT)
        for person, name in ((1, 'Gone'), (2, 'Alice'), (5, 'Bob'), (9, 'Latest')):
            conn.execute('INSERT INTO identities (id, name, encoding, enrollment_date) VALUES (?, ?, ?, ?)',
                         (person, name, self.face.tobytes() if name != 'Bob' else b'damaged', '2026-10-16'))
            conn.execute("INSERT INTO access_log (identity_id, name, timestamp, confidence) VALUES (?, ?, '2026-10-16', .5)", (person, name))
        conn.execute('DELETE FROM identities WHERE id IN (1, 9)')  # Leaves links to nobody, as very old versions did.
        conn.commit()
        conn.close()

    def open(self):
        db = DatabaseManager(str(self.path))
        self.addCleanup(db.close)
        return db

    def tables(self, path):
        conn = sqlite3.connect(path)
        try:
            return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            conn.close()

    def test_people_and_history_survive(self):
        db = self.open()
        self.assertEqual([(p['id'], p['name'], p['roll_number'], p['faces']) for p in db.people.search()[0]],
                         [(2, 'Alice', None, 0), (5, 'Bob', None, 0)])
        self.assertEqual(db.people.old_faces(), [2], 'her dlib face waits for conversion')
        logs = db.get_logs_by_date_range('2026-01-01', '2027-01-01')
        self.assertEqual({log['name']: log['identity_id'] for log in logs}, {'Gone': None, 'Alice': 2, 'Bob': 5, 'Latest': None})
        self.assertEqual(db.people.search(show='no_roll')[1], 2)
        self.assertTrue(db.people.update(2, 'Alice', '2021CS101'))
        self.assertGreater(db.people.add('New', 'N1'), 9, 'an old number was given to someone new')
        self.assertFalse({'identities', 'enrollment_history', 'old_access_log'} & self.tables(self.path))
        db.log_recognition(2, 'Alice', .9, event_key='x')
        with db.pool.get_connection() as conn:
            self.assertIn('idx_access_log_timestamp', {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")})

    def test_backup_is_made_once_and_is_complete(self):
        self.open().close()
        self.open().close()
        copies = list((self.root / 'backups').iterdir())
        self.assertEqual(len(copies), 1)
        conn = sqlite3.connect(copies[0])
        self.assertEqual(conn.execute('SELECT encoding FROM identities WHERE id = 2').fetchone()[0], self.face.tobytes())
        conn.close()

    def test_a_failed_conversion_changes_nothing(self):
        with patch.object(migrations, 'create', side_effect=sqlite3.OperationalError('disk full')), self.assertRaises(sqlite3.OperationalError):
            DatabaseManager(str(self.path))
        self.assertIn('identities', self.tables(self.path))
        self.assertNotIn('people', self.tables(self.path))
        self.assertEqual(self.open().people.search()[1], 2)

    def test_no_conversion_without_a_backup(self):
        with patch.object(migrations, 'backup', side_effect=OSError('disk full')), self.assertRaises(OSError):
            DatabaseManager(str(self.path))
        self.assertIn('identities', self.tables(self.path))

    def test_phase_three_database_gains_the_new_tables(self):
        db = self.open()
        admin = db.accounts.add('boss', 'a long test phrase', 'admin')
        token = db.accounts.start_login(admin)
        with db.pool.get_connection() as conn:
            for table in ('meal_photos', 'meal_corrections', 'meal_records', 'rebates', 'attempts', 'fee_rates', 'settings'):
                conn.execute(f'DROP TABLE {table}')
            conn.execute('ALTER TABLE logins DROP COLUMN scope')
            conn.execute('DROP VIEW usable_faces')
            conn.execute('ALTER TABLE face_templates DROP COLUMN model')
            conn.execute('PRAGMA user_version = 1')
        db.close()
        db = self.open()
        self.assertEqual(db.accounts.logged_in(token)['role'], 'admin')
        self.assertEqual(db.meals.check_in(2, 'face', datetime(2027, 1, 5, 12, 30)).name, 'Alice')

    def test_newer_database_is_refused(self):
        db = self.open()
        with db.pool.get_connection() as conn:
            conn.execute(f'PRAGMA user_version = {migrations.VERSION + 1}')
        db.close()
        with self.assertRaisesRegex(RuntimeError, 'newer version'):
            DatabaseManager(str(self.path))


if __name__ == '__main__':
    unittest.main()
