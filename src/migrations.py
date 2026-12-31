"""Database layout, and the one-time conversion of databases from older versions."""
import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from . import config

logger = logging.getLogger(__name__)

VERSION = 6

ACCESS_LOG = """
CREATE TABLE access_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    identity_id INTEGER REFERENCES people(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    confidence REAL NOT NULL,
    frame_id INTEGER,
    detection_model TEXT,
    match_distance REAL,
    session_id TEXT,
    status TEXT DEFAULT 'verified',
    decision TEXT,
    reason TEXT,
    action_outcome TEXT,
    action_detail TEXT,
    event_key TEXT
)"""

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS people (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        roll_number TEXT UNIQUE,  -- Empty only for people converted from an older version
        name TEXT NOT NULL,       -- Not unique: two students can share a name
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'closed')),
        pin_hash TEXT,
        pin_failures INTEGER NOT NULL DEFAULT 0,
        pin_locked_until REAL,
        created_at TEXT NOT NULL,
        closed_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS face_templates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
        encoding BLOB NOT NULL,
        quality REAL,
        source TEXT NOT NULL,
        created_at TEXT NOT NULL,
        model TEXT NOT NULL DEFAULT 'dlib'  -- Which recognition model made it
    )""",
    """CREATE TABLE IF NOT EXISTS person_photos (
        person_id INTEGER PRIMARY KEY REFERENCES people(id) ON DELETE CASCADE,
        jpeg BLOB NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('admin', 'staff')),
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS logins (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        expires_at REAL NOT NULL,
        scope TEXT NOT NULL DEFAULT 'person'  -- 'door' for the door screen, which can do very little
    )""",
    """CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS meal_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE RESTRICT,
        day TEXT NOT NULL,
        meal TEXT NOT NULL CHECK (meal IN ('breakfast', 'lunch', 'dinner', 'coupon')),
        method TEXT NOT NULL CHECK (method IN ('face', 'pin', 'staff', 'correction')),
        username TEXT,
        taken_at TEXT NOT NULL,
        cancelled_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS guest_meals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        day TEXT NOT NULL,
        meal TEXT NOT NULL CHECK (meal IN ('breakfast', 'lunch', 'dinner')),
        username TEXT NOT NULL,
        taken_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS snack_visits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER REFERENCES people(id) ON DELETE SET NULL,  -- Empty for people who are not enrolled
        day TEXT NOT NULL,
        taken_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS coupon_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        price INTEGER NOT NULL CHECK (price > 0),  -- Paise
        active INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE IF NOT EXISTS coupon_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE RESTRICT,
        amount INTEGER NOT NULL,  -- Paise: a booklet adds, a purchase takes away
        detail TEXT NOT NULL,
        username TEXT NOT NULL,
        created_at TEXT NOT NULL,
        undoes INTEGER UNIQUE REFERENCES coupon_entries(id)
    )""",
    """CREATE TABLE IF NOT EXISTS meal_photos (
        record_id INTEGER PRIMARY KEY REFERENCES meal_records(id) ON DELETE CASCADE,
        jpeg BLOB NOT NULL,
        taken_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS meal_corrections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE RESTRICT,
        day TEXT NOT NULL,
        meal TEXT NOT NULL,
        change TEXT NOT NULL CHECK (change IN ('add', 'remove')),
        reason TEXT NOT NULL,
        username TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS rebates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE RESTRICT,
        first_day TEXT NOT NULL,
        last_day TEXT NOT NULL,
        reason TEXT NOT NULL,
        username TEXT NOT NULL,
        created_at TEXT NOT NULL,
        ended_by TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS attempts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        taken_at TEXT NOT NULL,
        reason TEXT NOT NULL,
        person_id INTEGER REFERENCES people(id) ON DELETE SET NULL,
        jpeg BLOB
    )""",
    """CREATE TABLE IF NOT EXISTS fee_rates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        valid_from TEXT NOT NULL,   -- The newest entry for a day wins
        breakfast INTEGER NOT NULL,  -- All amounts are in paise
        lunch INTEGER NOT NULL,
        dinner INTEGER NOT NULL,
        fixed_monthly INTEGER NOT NULL,
        old_daily INTEGER,           -- What the old rule charges per day, eaten or not
        username TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        username TEXT NOT NULL,
        action TEXT NOT NULL,
        target TEXT,
        detail TEXT
    )""",
    ACCESS_LOG.replace('CREATE TABLE', 'CREATE TABLE IF NOT EXISTS'),
    """CREATE TABLE IF NOT EXISTS sessions (
        id TEXT PRIMARY KEY,
        start_time TEXT NOT NULL,
        end_time TEXT,
        total_recognitions INTEGER DEFAULT 0,
        unique_identities INTEGER DEFAULT 0,
        status TEXT DEFAULT 'active'
    )""",
    """CREATE TABLE IF NOT EXISTS performance_metrics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        frame_latency_ms REAL,
        recognition_latency_ms REAL,
        fps REAL,
        queue_size INTEGER,
        memory_mb REAL,
        identities_count INTEGER,
        notes TEXT
    )""",
    'CREATE INDEX IF NOT EXISTS idx_people_name ON people(name)',
    # The database itself guarantees one counted meal per person, day and meal.
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_one_meal ON meal_records(person_id, day, meal)
       WHERE cancelled_at IS NULL AND meal != 'coupon'""",
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_one_snack ON snack_visits(person_id, day) WHERE person_id IS NOT NULL',
    'CREATE INDEX IF NOT EXISTS idx_snacks_day ON snack_visits(day)',
    'CREATE INDEX IF NOT EXISTS idx_coupons_person ON coupon_entries(person_id, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_guests_day ON guest_meals(day)',
    'CREATE INDEX IF NOT EXISTS idx_meals_day ON meal_records(day, person_id)',
    'CREATE INDEX IF NOT EXISTS idx_meals_taken ON meal_records(taken_at)',
    'CREATE INDEX IF NOT EXISTS idx_meals_person ON meal_records(person_id, day)',
    'CREATE INDEX IF NOT EXISTS idx_corrections_person ON meal_corrections(person_id, day)',
    'CREATE INDEX IF NOT EXISTS idx_rebates_person ON rebates(person_id, first_day)',
    'CREATE INDEX IF NOT EXISTS idx_attempts_taken ON attempts(taken_at)',
    'CREATE INDEX IF NOT EXISTS idx_faces_person ON face_templates(person_id)',
    'CREATE INDEX IF NOT EXISTS idx_logins_user ON logins(user_id)',
    'CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_log(timestamp)',
    'CREATE INDEX IF NOT EXISTS idx_access_log_timestamp ON access_log(timestamp)',
    'CREATE INDEX IF NOT EXISTS idx_access_log_identity_id ON access_log(identity_id)',
    'CREATE INDEX IF NOT EXISTS idx_access_log_session_id ON access_log(session_id)',
    'CREATE INDEX IF NOT EXISTS idx_access_log_name_time ON access_log(name, timestamp)',
    'CREATE INDEX IF NOT EXISTS idx_access_log_time_status ON access_log(timestamp, status)',
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_access_event ON access_log(event_key)',
    'CREATE INDEX IF NOT EXISTS idx_sessions_start_time ON sessions(start_time)',
    'CREATE INDEX IF NOT EXISTS idx_metrics_timestamp ON performance_metrics(timestamp)',
]

LOG_COLUMNS = ('id', 'name', 'timestamp', 'confidence', 'frame_id', 'detection_model', 'match_distance', 'session_id', 'status')
ADDED_LOG_COLUMNS = ('decision', 'reason', 'action_outcome', 'action_detail', 'event_key')


def usable_faces():
    """Faces of different models cannot be compared, so everything reads faces through this view."""
    return f"CREATE VIEW usable_faces AS SELECT * FROM face_templates WHERE model = '{config.FACE_MODEL}'"


def has_old_layout(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'identities'").fetchone() is not None


def prepare(conn, db_file):
    """Create the current layout, first converting an older database after backing it up."""
    version = conn.execute('PRAGMA user_version').fetchone()[0]
    if version > VERSION:
        raise RuntimeError('This database was written by a newer version of the program. Update the program first.')
    if has_old_layout(conn):
        if db_file != ':memory:':
            logger.warning('Converting the database. A copy of the old one is in %s', backup(conn, db_file))
        # Replacing a referenced table is only possible with enforcement off; checked below instead.
        conn.execute('PRAGMA foreign_keys = OFF')
        try:
            convert(conn)
        finally:
            conn.execute('PRAGMA foreign_keys = ON')
    else:
        if 0 < version < 6 and db_file != ':memory:':
            logger.warning('Preparing the database for the new face model. A copy of the old one is in %s', backup(conn, db_file))
        conn.execute('BEGIN IMMEDIATE')
        try:
            version = conn.execute('PRAGMA user_version').fetchone()[0]
            if version == 1:
                conn.execute("ALTER TABLE logins ADD COLUMN scope TEXT NOT NULL DEFAULT 'person'")
            if 0 < version < 6:
                conn.execute("ALTER TABLE face_templates ADD COLUMN model TEXT NOT NULL DEFAULT 'dlib'")
            create(conn)
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise


def create(conn):
    for statement in SCHEMA:
        conn.execute(statement)
    conn.execute('DROP VIEW IF EXISTS usable_faces')
    conn.execute(usable_faces())
    conn.execute(f'PRAGMA user_version = {VERSION}')


def backup(conn, db_file):
    folder = Path(db_file).resolve().parent / 'backups'
    folder.mkdir(exist_ok=True)
    path = folder / f"{Path(db_file).stem}-before-update-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
    copy = sqlite3.connect(path)
    try:
        conn.backup(copy)
        if copy.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('The backup copy is damaged, so the database was not converted.')
    finally:
        copy.close()
    return path


def convert(conn):
    """Turn identities into people, keeping their IDs so the access history still points at them."""
    conn.execute('BEGIN EXCLUSIVE')
    try:
        if has_old_layout(conn):  # Another process may have converted it while we waited.
            sequences = dict(conn.execute('SELECT name, seq FROM sqlite_sequence').fetchall())
            for statement in SCHEMA[:3]:
                conn.execute(statement)
            conn.execute("""INSERT INTO people (id, name, created_at)
                            SELECT id, name, enrollment_date FROM identities""")
            conn.execute("""INSERT INTO face_templates (person_id, encoding, quality, source, created_at)
                            SELECT id, encoding, quality_score, 'converted', enrollment_date
                            FROM identities WHERE length(encoding) = 1024""")

            present = {row[1] for row in conn.execute('PRAGMA table_info(access_log)')}
            columns = [*LOG_COLUMNS, *(name for name in ADDED_LOG_COLUMNS if name in present)]
            conn.execute('ALTER TABLE access_log RENAME TO old_access_log')
            conn.execute(ACCESS_LOG)
            names = ', '.join(columns)
            conn.execute(f"""INSERT INTO access_log (identity_id, {names})
                             SELECT (SELECT id FROM people WHERE people.id = identity_id), {names} FROM old_access_log""")
            for table in ('old_access_log', 'enrollment_history', 'identities'):
                conn.execute(f'DROP TABLE IF EXISTS {table}')
            create(conn)
            # Never hand a deleted person's number to someone new.
            for table, old in (('people', 'identities'), ('access_log', 'access_log')):
                if old in sequences:
                    conn.execute('DELETE FROM sqlite_sequence WHERE name = ?', (table,))
                    conn.execute('INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)', (table, sequences[old]))
            if conn.execute('PRAGMA foreign_key_check').fetchone():
                raise RuntimeError('The converted records do not match up, so the database was left as it was.')
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
