"""Persistent, manually identified face memory. SQLite is authoritative; CSV is a projection."""
from contextlib import contextmanager
from datetime import datetime, timezone
import csv
import hashlib
import io
import logging
import os
from pathlib import Path
import tempfile
import threading
import time

import cv2
import numpy as np
from . import config

logger = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS unknown_people (
 id INTEGER PRIMARY KEY AUTOINCREMENT, first_seen REAL NOT NULL, last_seen REAL NOT NULL,
 status TEXT NOT NULL DEFAULT 'Unknown', identity_id INTEGER REFERENCES identities(id) ON DELETE SET NULL,
 assigned_name TEXT, template BLOB, anchor BLOB, sessions INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS unknown_last_seen ON unknown_people(last_seen);
CREATE TABLE IF NOT EXISTS unknown_samples (
 id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES unknown_people(id),
 encoding BLOB NOT NULL, quality REAL NOT NULL, image BLOB NOT NULL, digest TEXT NOT NULL,
 pose REAL, captured_at REAL NOT NULL, UNIQUE(person_id,digest)
);
CREATE INDEX IF NOT EXISTS unknown_samples_person ON unknown_samples(person_id);
CREATE TABLE IF NOT EXISTS unknown_encounters (
 person_id INTEGER NOT NULL REFERENCES unknown_people(id), encounter TEXT NOT NULL,
 PRIMARY KEY(person_id,encounter)
);
CREATE TABLE IF NOT EXISTS unknown_name_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES unknown_people(id),
 assigned_name TEXT NOT NULL, identity_id INTEGER, timestamp REAL NOT NULL
);
"""


def label(person_id):
    return f'Unknown{person_id:04d}'


def utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec='seconds')


def vector(value):
    result = np.asarray(value, dtype=np.float64)
    if result.shape != (128,) or not np.isfinite(result).all() or np.linalg.norm(result) < 1e-10:
        raise ValueError('A finite, nonzero 128-dimensional embedding is required.')
    return result / np.linalg.norm(result)


def distance(a, b):
    return float(max(0, 1 - np.dot(a, b)))


def get_unknown_store(db):
    # A single store serializes CSV replacement and identity changes in this process.
    with _stores_lock:
        if not hasattr(db, '_unknown_store'):
            db._unknown_store = UnknownStore(db)
        return db._unknown_store


_stores_lock = threading.Lock()


class UnknownStore:
    def __init__(self, db, csv_path=None):
        self.db, self.lock = db, threading.RLock()
        self.csv_path = Path(csv_path or Path(db.db_file).resolve().parent / 'unknown_identity_history.csv')
        if db.db_file == ':memory:' and csv_path is None:
            self.csv_path = None
        self.error = None
        self.version = 0
        self.retired_ids = set()
        with db.pool.get_connection() as conn:
            conn.execute('PRAGMA secure_delete=ON')
            conn.executescript(SCHEMA)
            if 'anchor' not in {r['name'] for r in conn.execute('PRAGMA table_info(unknown_people)')}:
                conn.execute('ALTER TABLE unknown_people ADD COLUMN anchor BLOB')
                conn.execute('UPDATE unknown_people SET anchor=template')
        self.expire()
        self.export_csv()

    @contextmanager
    def transaction(self):
        with self.lock, self.db.pool.get_connection() as conn:
            conn.execute('PRAGMA secure_delete=ON')
            conn.execute('BEGIN IMMEDIATE')
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            self.version += 1

    def templates(self):
        with self.lock, self.db.pool.get_connection() as conn:
            return [dict(id=r['id'], vector=np.frombuffer(r['template'], dtype=np.float64).copy(),
                         identity_id=r['identity_id'], assigned_name=r['assigned_name'])
                    for r in conn.execute('SELECT * FROM unknown_people WHERE template IS NOT NULL')]

    def resolve(self, samples, encounter, excluded=(), person_id=None, now=None):
        """Match using every observation, then retain only useful, bounded exemplars."""
        now = time.time() if now is None else now
        if not samples:
            raise ValueError('Face observations are required.')
        prepared = []
        for sample in samples:
            embedding = vector(sample['encoding'])
            quality = float(sample['quality'])
            if not np.isfinite(quality) or not config.UNKNOWN_MIN_QUALITY <= quality <= 1:
                raise ValueError('Face observation quality is insufficient.')
            crop = sample['crop']
            if crop is None or crop.size == 0:
                raise ValueError('An image is required.')
            scale = min(1, 240 / max(crop.shape[:2]))
            crop = cv2.resize(crop, None, fx=scale, fy=scale) if scale < 1 else crop
            ok, image = cv2.imencode('.jpg', crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if not ok:
                raise RuntimeError('Unknown face image encoding failed.')
            image = image.tobytes()
            prepared.append(dict(encoding=embedding, quality=quality, image=image,
                                 digest=hashlib.sha256(image).hexdigest(), pose=sample.get('pose')))
        centroid = vector(np.average([s['encoding'] for s in prepared], axis=0,
                                     weights=[s['quality'] for s in prepared]))
        with self.transaction() as conn:
            people = list(conn.execute('SELECT * FROM unknown_people WHERE template IS NOT NULL'))
            ranked = sorted((max(distance(s['encoding'], np.frombuffer(p[key], dtype=np.float64))
                                  for s in prepared for key in ('template','anchor')), p['id']) for p in people)
            if person_id is not None:
                candidates = [p for p in people if p['id'] == person_id]
                if not candidates or person_id in excluded:
                    return None
                if any(distance(s['encoding'], np.frombuffer(candidates[0][key], dtype=np.float64)) > config.UNKNOWN_MATCH_THRESHOLD
                       for s in prepared for key in ('template','anchor')):
                    return None
            elif ranked and ranked[0][0] <= config.UNKNOWN_MATCH_THRESHOLD:
                best, candidate = ranked[0]
                runner = ranked[1][0] if len(ranked) > 1 else float('inf')
                # A conflicting simultaneous observation must not become a duplicate match.
                if candidate in excluded or runner - best < config.UNKNOWN_MIN_MARGIN:
                    return None
                person_id = candidate
            else:
                if len(prepared) < config.UNKNOWN_MIN_OBSERVATIONS:
                    return None
                if any(distance(s['encoding'], centroid) > config.UNKNOWN_MATCH_THRESHOLD for s in prepared):
                    return None
                person_id = conn.execute('INSERT INTO unknown_people(first_seen,last_seen,anchor) VALUES (?,?,?)',
                                         (now, now, centroid.tobytes())).lastrowid
            inserted = conn.execute('INSERT OR IGNORE INTO unknown_encounters VALUES (?,?)',
                                    (person_id, encounter)).rowcount
            conn.execute('UPDATE unknown_people SET last_seen=?,sessions=sessions+? WHERE id=?',
                         (now, inserted, person_id))
            for s in prepared:
                existing = list(conn.execute('SELECT * FROM unknown_samples WHERE person_id=? ORDER BY quality DESC', (person_id,)))
                duplicate = next((r for r in existing if r['digest'] == s['digest']), None)
                if duplicate is not None:
                    if s['quality'] > duplicate['quality']:
                        conn.execute('UPDATE unknown_samples SET quality=?,encoding=? WHERE id=?',
                                     (s['quality'], s['encoding'].tobytes(), duplicate['id']))
                    continue
                nearest = min(existing, key=lambda r: distance(s['encoding'], np.frombuffer(r['encoding'], dtype=np.float64)), default=None)
                redundant = nearest is not None and distance(s['encoding'], np.frombuffer(nearest['encoding'], dtype=np.float64)) < .001
                different_pose = nearest is not None and s['pose'] is not None and nearest['pose'] is not None and abs(s['pose']-nearest['pose']) > .15
                if redundant and not different_pose and len(existing) >= config.UNKNOWN_MIN_OBSERVATIONS:
                    if s['quality'] <= nearest['quality']:
                        continue
                    conn.execute('DELETE FROM unknown_samples WHERE id=?', (nearest['id'],))
                elif len(existing) >= config.UNKNOWN_MAX_SAMPLES:
                    worst = existing[-1]
                    if s['quality'] <= worst['quality']:
                        continue
                    conn.execute('DELETE FROM unknown_samples WHERE id=?', (worst['id'],))
                conn.execute('INSERT INTO unknown_samples(person_id,encoding,quality,image,digest,pose,captured_at) VALUES (?,?,?,?,?,?,?)',
                             (person_id, s['encoding'].tobytes(), s['quality'], s['image'], s['digest'], s['pose'], now))
            bank = list(conn.execute('SELECT encoding,quality FROM unknown_samples WHERE person_id=?', (person_id,)))
            template = vector(np.average([np.frombuffer(r['encoding'], dtype=np.float64) for r in bank],
                                        axis=0, weights=[r['quality'] for r in bank]))
            conn.execute('UPDATE unknown_people SET template=? WHERE id=?', (template.tobytes(), person_id))
        self.export_csv()
        return person_id

    def touch_known(self, identity_id, encounter, now=None):
        with self.transaction() as conn:
            for r in conn.execute('SELECT id FROM unknown_people WHERE identity_id=? AND status<>"Deleted"', (identity_id,)).fetchall():
                inserted = conn.execute('INSERT OR IGNORE INTO unknown_encounters VALUES (?,?)', (r['id'], encounter)).rowcount
                conn.execute('UPDATE unknown_people SET last_seen=?,sessions=sessions+?,status="Identified" WHERE id=?',
                             (time.time() if now is None else now, inserted, r['id']))

    def identify(self, person_id, name=None, identity_id=None, rename=False):
        if identity_id is None and (not isinstance(name, str) or not name.strip() or len(name.strip()) > 120 or any(ord(c) < 32 for c in name)):
            raise ValueError('Enter a name of 1–120 characters.')
        with self.transaction() as conn:
            person = conn.execute('SELECT * FROM unknown_people WHERE id=?', (person_id,)).fetchone()
            if person is None:
                raise LookupError('Unknown identity was not found.')
            if person['status'] == 'Deleted':
                raise ValueError('This archive was deleted.')
            now = utc(time.time())
            if identity_id is not None:
                known = conn.execute('SELECT * FROM identities WHERE id=?', (identity_id,)).fetchone()
                if known is None:
                    raise ValueError('Select an existing enrolled identity.')
                name = known['name']
            else:
                name = name.strip()
                existing = conn.execute('SELECT id FROM identities WHERE name=? COLLATE NOCASE', (name,)).fetchone()
                if existing and not (rename and existing['id'] == person['identity_id']):
                    raise FileExistsError('That name is enrolled. Explicitly choose its existing profile to link it.')
                if rename:
                    identity_id = person['identity_id']
                    if identity_id is None or conn.execute('SELECT id FROM identities WHERE id=?', (identity_id,)).fetchone() is None:
                        raise ValueError('This record has no enrolled profile to rename.')
                    conn.execute('UPDATE identities SET name=? WHERE id=?', (name, identity_id))
                    others = conn.execute('SELECT id FROM unknown_people WHERE identity_id=? AND id<>?', (identity_id, person_id)).fetchall()
                    conn.execute('UPDATE unknown_people SET assigned_name=? WHERE identity_id=?', (name, identity_id))
                    for other in others:
                        conn.execute('INSERT INTO unknown_name_events(person_id,assigned_name,identity_id,timestamp) VALUES (?,?,?,?)',
                                     (other['id'], name, identity_id, time.time()))
                else:
                    identity_id = self._enroll(conn, person, person_id, name, now)
            conn.execute('UPDATE unknown_people SET assigned_name=?,identity_id=?,status="Identified" WHERE id=?',
                         (name, identity_id, person_id))
            conn.execute('INSERT INTO unknown_name_events(person_id,assigned_name,identity_id,timestamp) VALUES (?,?,?,?)',
                         (person_id, name, identity_id, time.time()))
        self.export_csv()
        return identity_id

    @staticmethod
    def _enroll(conn, person, person_id, name, now):
        if person['template'] is None:
            raise ValueError('Biometric samples have expired. Enroll a fresh capture first, then link that profile.')
        quality = conn.execute('SELECT MAX(quality) FROM unknown_samples WHERE person_id=?', (person_id,)).fetchone()[0]
        identity_id = conn.execute('INSERT INTO identities(name,encoding,enrollment_date,quality_score,notes) VALUES (?,?,?,?,?)',
            (name, person['template'], now, quality, 'Manually confirmed from '+label(person_id))).lastrowid
        conn.execute('INSERT INTO enrollment_history(identity_id,encoding,quality_score,timestamp,status,notes) VALUES (?,?,?,?,?,?)',
                     (identity_id, person['template'], quality, now, 'completed', label(person_id)))
        return identity_id

    def expire(self, now=None, person_id=None):
        now = time.time() if now is None else now
        with self.transaction() as conn:
            rows = conn.execute('SELECT id FROM unknown_people WHERE id=?' if person_id is not None else
                                'SELECT id FROM unknown_people WHERE template IS NOT NULL AND last_seen<?',
                                (person_id,) if person_id is not None else (now-config.UNKNOWN_RETENTION_DAYS*86400,)).fetchall()
            for r in rows:
                self.retired_ids.add(r['id'])
                conn.execute('DELETE FROM unknown_samples WHERE person_id=?', (r['id'],))
                conn.execute('DELETE FROM unknown_encounters WHERE person_id=?', (r['id'],))
                conn.execute('UPDATE unknown_people SET template=NULL,anchor=NULL,status=? WHERE id=?',
                             ('Deleted' if person_id is not None else 'Expired', r['id']))
        if rows:
            self.export_csv()

    def list_people(self, query='', status='', offset=0, limit=20):
        if status not in ('', 'Unknown', 'Identified', 'Expired', 'Deleted') or not 0 <= offset or not 1 <= limit <= 50:
            raise ValueError('Invalid history filter or page.')
        with self.lock, self.db.pool.get_connection() as conn:
            rows = conn.execute('SELECT * FROM unknown_people WHERE (?="" OR status=?) AND '
                '(assigned_name LIKE ? OR printf("Unknown%04d",id) LIKE ?) ORDER BY last_seen DESC,id DESC LIMIT ? OFFSET ?',
                (status, status, '%'+query[:120]+'%', '%'+query[:120]+'%', limit+1, offset)).fetchall()
            people = []
            for r in rows[:limit]:
                samples = [s['id'] for s in conn.execute('SELECT id FROM unknown_samples WHERE person_id=? ORDER BY quality DESC', (r['id'],))]
                events = [dict(e) for e in conn.execute('SELECT assigned_name,identity_id,timestamp FROM unknown_name_events WHERE person_id=? ORDER BY id', (r['id'],))]
                people.append(dict(id=r['id'], unknown_id=label(r['id']), assigned_name=r['assigned_name'],
                    identity_id=r['identity_id'], first_seen=utc(r['first_seen']), last_seen=utc(r['last_seen']),
                    sessions=r['sessions'], status=r['status'], samples=samples, naming_history=events))
            return dict(people=people, has_more=len(rows)>limit)

    def image(self, person_id, sample_id):
        with self.lock, self.db.pool.get_connection() as conn:
            r = conn.execute('SELECT image FROM unknown_samples WHERE person_id=? AND id=?', (person_id, sample_id)).fetchone()
            return r['image'] if r else None

    def export_csv(self):
        with self.lock:
            with self.db.pool.get_connection() as conn:
                rows = conn.execute('SELECT * FROM unknown_people ORDER BY id').fetchall()
            output = io.StringIO(newline='')
            writer = csv.writer(output)
            writer.writerow(['Unknown ID','Assigned Name','First Detected','Last Detected','Status','Detection Sessions','Enrolled Identity ID'])
            for r in rows:
                name = r['assigned_name'] or ''
                if name.startswith(('=', '+', '-', '@')):
                    name = "'"+name
                writer.writerow([label(r['id']),name,utc(r['first_seen']),utc(r['last_seen']),r['status'],r['sessions'],r['identity_id'] or ''])
            content = output.getvalue()
            if self.csv_path is not None:
                temporary = None
                try:
                    self.csv_path.parent.mkdir(parents=True, exist_ok=True)
                    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='', dir=self.csv_path.parent, delete=False) as f:
                        temporary = f.name
                        f.write(content)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(temporary, self.csv_path)
                    self.error = None
                except OSError as exc:
                    self.error = 'Identity CSV export failed: '+str(exc)
                    logger.exception(self.error)
                finally:
                    if temporary and os.path.exists(temporary):
                        os.unlink(temporary)
            return content
