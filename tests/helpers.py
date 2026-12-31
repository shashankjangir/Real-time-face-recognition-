"""Shared set-up for tests."""
import itertools

from src import auth, config
from src.database import DatabaseManager

_numbers = itertools.count(1)


def add_person(db, name, encoding, roll=None, quality=1.0):
    """Store a person with one face exactly as given, even if it is damaged."""
    person_id = db.people.add(name, roll or f'R{next(_numbers)}')
    with db.transaction() as conn:
        conn.execute("INSERT INTO face_templates (person_id, encoding, quality, source, created_at, model) VALUES (?, ?, ?, 'test', '', ?)",
                     (person_id, encoding.astype('float64').tobytes(), quality, config.FACE_MODEL))
    return person_id


def sign_in(client, db, role='admin', username=None):
    """Give a test browser a working login without the slow password step."""
    username = username or f'{role}-{next(_numbers)}'
    with db.transaction() as conn:
        user_id = conn.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES (?, 'unusable', ?, '')",
                               (username, role)).lastrowid
    client.set_cookie(auth.COOKIE, db.accounts.start_login(user_id))
    client.environ_base['HTTP_X_STATION'] = '1'
    return user_id


def memory_db(test):
    db = DatabaseManager(':memory:')
    test.addCleanup(db.close)
    return db
