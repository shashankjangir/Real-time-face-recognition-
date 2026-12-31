"""People, their stored faces and their backup PINs."""
import re
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime

import numpy as np
from werkzeug.security import check_password_hash, generate_password_hash

from . import config

ROLL_NUMBER = re.compile(r'[A-Z0-9][A-Z0-9._-]{0,31}')
RESERVED_NAMES = {'unknown', 'system', 'guest', 'welcome'}  # Used by the access history for non-people.
WEAK_PINS = {str(digit) * 4 for digit in range(10)} | {'1234', '4321', '0123'}


class PersonError(ValueError):
    """The request cannot be carried out; the message is safe to show."""


class PinLocked(PersonError):
    pass


def clean_name(value):
    if not isinstance(value, str):
        raise PersonError('Name must be text.')
    name = ' '.join(unicodedata.normalize('NFC', value).split())
    if not name or len(name) > 120:
        raise PersonError('Name must have 1 to 120 characters.')
    if any(unicodedata.category(char) == 'Cc' for char in name):
        raise PersonError('Name contains characters that cannot be shown.')
    if name.casefold() in RESERVED_NAMES:
        raise PersonError(f'"{name}" is reserved and cannot be used as a name.')
    return name


def clean_roll(value):
    if not isinstance(value, str):
        raise PersonError('Roll number must be text.')
    roll = ''.join(value.split()).upper()
    if not ROLL_NUMBER.fullmatch(roll):
        raise PersonError('Roll number must have 1 to 32 letters, digits, dots, dashes or underscores.')
    return roll


def like_pattern(text):
    """Match text anywhere, taking % and _ literally."""
    return '%' + re.sub(r'([\\%_])', r'\\\1', ' '.join(text.split())) + '%'


def now():
    return datetime.now().isoformat()


class People:
    SUMMARY = """
        SELECT people.id, roll_number, name, status, people.created_at, closed_at,
               pin_hash IS NOT NULL AS has_pin,
               EXISTS (SELECT 1 FROM person_photos WHERE person_id = people.id) AS has_photo,
               (SELECT COUNT(*) FROM usable_faces WHERE person_id = people.id) AS faces
        FROM people"""
    FILTERS = {'all': '1', 'active': "status = 'active'", 'closed': "status = 'closed'",
               'no_face': "status = 'active' AND NOT EXISTS (SELECT 1 FROM usable_faces WHERE person_id = people.id)",
               'no_roll': 'roll_number IS NULL'}

    def __init__(self, db):
        self.db = db

    # -- finding -----------------------------------------------------------
    def get(self, person_id):
        with self.db.pool.get_connection() as conn:
            row = conn.execute(self.SUMMARY + ' WHERE people.id = ?', (person_id,)).fetchone()
        return dict(row) if row else None

    def by_roll(self, roll):
        with self.db.pool.get_connection() as conn:
            row = conn.execute(self.SUMMARY + ' WHERE roll_number = ?', (clean_roll(roll),)).fetchone()
        return dict(row) if row else None

    def named(self, name):
        with self.db.pool.get_connection() as conn:
            return [dict(row) for row in conn.execute(self.SUMMARY + ' WHERE name = ? ORDER BY people.id', (name,))]

    def search(self, text='', show='all', limit=50, offset=0):
        """Return one page of matching people and the total number of matches."""
        if show not in self.FILTERS:
            raise PersonError('Unknown filter.')
        pattern = like_pattern(text)
        where = f" WHERE {self.FILTERS[show]} AND (name LIKE ? ESCAPE '\\' OR roll_number LIKE ? ESCAPE '\\')"
        with self.db.pool.get_connection() as conn:
            total = conn.execute('SELECT COUNT(*) FROM people' + where, (pattern, pattern)).fetchone()[0]
            rows = conn.execute(self.SUMMARY + where + ' ORDER BY name COLLATE NOCASE, roll_number, people.id LIMIT ? OFFSET ?',
                                (pattern, pattern, limit, offset)).fetchall()
        return [dict(row) for row in rows], total

    def is_active(self, person_id):
        with self.db.pool.get_connection() as conn:
            return conn.execute("SELECT 1 FROM people WHERE id = ? AND status = 'active'", (person_id,)).fetchone() is not None

    # -- details -----------------------------------------------------------
    def add(self, name, roll_number):
        name, roll = clean_name(name), clean_roll(roll_number)
        try:
            with self.db.transaction() as conn:
                return conn.execute('INSERT INTO people (roll_number, name, created_at) VALUES (?, ?, ?)',
                                    (roll, name, now())).lastrowid
        except sqlite3.IntegrityError:
            raise self._roll_taken(roll) from None

    def update(self, person_id, name, roll_number):
        name, roll = clean_name(name), clean_roll(roll_number)
        try:
            with self.db.transaction() as conn:
                return conn.execute('UPDATE people SET name = ?, roll_number = ? WHERE id = ?',
                                    (name, roll, person_id)).rowcount > 0
        except sqlite3.IntegrityError:
            raise self._roll_taken(roll) from None

    @staticmethod
    def _roll_taken(roll):
        return PersonError(f'Roll number {roll} is already used by someone else.')

    def close(self, person_id):
        """End an account: history stays, but the face data, photo and PIN are removed."""
        with self.db.transaction() as conn:
            changed = conn.execute("""UPDATE people SET status = 'closed', closed_at = ?, pin_hash = NULL,
                                      pin_failures = 0, pin_locked_until = NULL WHERE id = ? AND status = 'active'""",
                                   (now(), person_id)).rowcount > 0
            if changed:
                self._drop_faces(conn, person_id)
                conn.execute('DELETE FROM meal_photos WHERE record_id IN (SELECT id FROM meal_records WHERE person_id = ?)', (person_id,))
                conn.execute('UPDATE attempts SET jpeg = NULL WHERE person_id = ?', (person_id,))
        if changed:
            self.db.purge_deleted_data()
        return changed

    def reopen(self, person_id):
        with self.db.transaction() as conn:
            return conn.execute("UPDATE people SET status = 'active', closed_at = NULL WHERE id = ? AND status = 'closed'",
                                (person_id,)).rowcount > 0

    def delete(self, person_id):
        """Remove a person completely. Access history keeps their name but not the link."""
        try:
            with self.db.transaction() as conn:
                deleted = conn.execute('DELETE FROM people WHERE id = ?', (person_id,)).rowcount > 0
        except sqlite3.IntegrityError:
            raise PersonError('This person has meal, rebate or coupon records, which must be kept. Close the account instead.') from None
        if deleted:
            self.db.purge_deleted_data()
        return deleted

    # -- faces -------------------------------------------------------------
    def templates(self):
        """Every usable face of every active person, grouped by person."""
        with self.db.pool.get_connection() as conn:
            return conn.execute("""SELECT person_id, name, encoding FROM usable_faces
                                   JOIN people ON people.id = person_id
                                   WHERE status = 'active' ORDER BY person_id, usable_faces.id""").fetchall()

    def add_face(self, person_id, encoding, quality=1.0, source='camera', photo=None):
        """Store one more face and return how many the person now has."""
        vector = np.asarray(encoding, dtype=np.float64)
        if vector.shape != (config.EMBEDDING_SIZE,) or not np.isfinite(vector).all() or np.linalg.norm(vector) < 1e-10:
            raise PersonError('Invalid face data. Please capture again.')
        vector = vector / np.linalg.norm(vector)
        with self.db.transaction() as conn:
            person = conn.execute('SELECT status FROM people WHERE id = ?', (person_id,)).fetchone()
            if person is None or person['status'] != 'active':
                raise PersonError('This account is closed or no longer exists.')
            count = conn.execute('SELECT COUNT(*) FROM usable_faces WHERE person_id = ?', (person_id,)).fetchone()[0]
            if count >= config.MAX_FACES_PER_PERSON:
                raise PersonError(f'This person already has {count} faces. Remove them first to start again.')
            conn.execute('INSERT INTO face_templates (person_id, encoding, quality, source, created_at, model) VALUES (?, ?, ?, ?, ?, ?)',
                         (person_id, vector.tobytes(), quality, source, now(), config.FACE_MODEL))
            if photo:
                conn.execute('INSERT OR IGNORE INTO person_photos (person_id, jpeg) VALUES (?, ?)', (person_id, photo))
        return count + 1

    def old_faces(self):
        """IDs of people who still have faces from another recognition model."""
        with self.db.pool.get_connection() as conn:
            return [row[0] for row in conn.execute('SELECT DISTINCT person_id FROM face_templates WHERE model != ? ORDER BY person_id', (config.FACE_MODEL,))]

    def replace_old_faces(self, person_id, encoding=None, quality=1.0):
        """Drop faces of other models, putting one made from the enrolled photo in their place if given."""
        with self.db.transaction() as conn:
            conn.execute('DELETE FROM face_templates WHERE person_id = ? AND model != ?', (person_id, config.FACE_MODEL))
        if encoding is not None and not self.get(person_id)['faces']:
            self.add_face(person_id, encoding, quality, 'enrolled photo')

    def remove_faces(self, person_id):
        with self.db.transaction() as conn:
            removed = self._drop_faces(conn, person_id)
        if removed:
            self.db.purge_deleted_data()
        return removed

    @staticmethod
    def _drop_faces(conn, person_id):
        conn.execute('DELETE FROM person_photos WHERE person_id = ?', (person_id,))
        return conn.execute('DELETE FROM face_templates WHERE person_id = ?', (person_id,)).rowcount

    def photo(self, person_id):
        with self.db.pool.get_connection() as conn:
            row = conn.execute('SELECT jpeg FROM person_photos WHERE person_id = ?', (person_id,)).fetchone()
        return bytes(row['jpeg']) if row else None

    def face_warnings(self, person_id, encoding):
        """Explain why saving this face could cause mix-ups, as (message, whose face); empty when fine."""
        rows = [row for row in self.templates() if len(row['encoding']) == config.EMBEDDING_SIZE * 8]
        if not rows:
            return []
        query = np.asarray(encoding, dtype=np.float64)
        faces = np.frombuffer(b''.join(row['encoding'] for row in rows), dtype=np.float64).reshape(-1, config.EMBEDDING_SIZE)
        distances = 1 - faces @ (query / np.linalg.norm(query))
        owners = np.array([row['person_id'] for row in rows])
        warnings = []
        own = distances[owners == person_id]
        if len(own) and own.min() > config.RECOGNITION_THRESHOLD:
            warnings.append(("This face does not match this person's earlier photos. Check that it is the same person.", person_id))
        close = (owners != person_id) & (distances < config.RECOGNITION_THRESHOLD + config.RECOGNITION_MIN_MARGIN)
        if close.any():
            other = self.get(int(owners[close][np.argmin(distances[close])]))
            if other:
                warnings.append((f"This face looks like {other['name']} ({other['roll_number'] or 'no roll number'}). "
                                 'If both are saved, neither may be recognised.', other['id']))
        return warnings

    # -- PINs --------------------------------------------------------------
    def set_pin(self, person_id, pin):
        if not isinstance(pin, str) or not re.fullmatch(r'[0-9]{4}', pin):
            raise PersonError('PIN must be exactly 4 digits.')
        if pin in WEAK_PINS:
            raise PersonError('That PIN is too easy to guess. Choose another.')
        hashed = generate_password_hash(pin)
        with self.db.transaction() as conn:
            return conn.execute("""UPDATE people SET pin_hash = ?, pin_failures = 0, pin_locked_until = NULL
                                   WHERE id = ? AND status = 'active'""", (hashed, person_id)).rowcount > 0

    def check_pin(self, roll_number, pin):
        """Return the person, None if wrong, or raise PinLocked after too many tries."""
        try:
            roll = clean_roll(roll_number)
        except PersonError:
            roll = None
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM people WHERE roll_number = ? AND status = 'active' AND pin_hash IS NOT NULL",
                               (roll,)).fetchone()
            if row:
                if row['pin_locked_until'] and row['pin_locked_until'] > time.time():
                    raise PinLocked('Too many wrong tries. Wait a few minutes or ask staff.')
                # Count the try before checking it, so simultaneous guesses cannot exceed the limit.
                failures = row['pin_failures'] + 1
                locked = time.time() + config.PIN_LOCK_SECONDS if failures >= config.PIN_MAX_FAILURES else None
                conn.execute('UPDATE people SET pin_failures = ?, pin_locked_until = ? WHERE id = ?',
                             (0 if locked else failures, locked, row['id']))
        correct = check_password_hash(row['pin_hash'] if row else unused_hash(), pin if isinstance(pin, str) else '')
        if not row or not correct:
            return None
        with self.db.transaction() as conn:
            conn.execute('UPDATE people SET pin_failures = 0, pin_locked_until = NULL WHERE id = ?', (row['id'],))
        return self.get(row['id'])


_unused_hash = None
_unused_hash_lock = threading.Lock()


def unused_hash():
    """A hash nothing matches, so a missing account takes as long to check as a real one."""
    global _unused_hash
    with _unused_hash_lock:
        if _unused_hash is None:
            _unused_hash = generate_password_hash('no such account')
        return _unused_hash
