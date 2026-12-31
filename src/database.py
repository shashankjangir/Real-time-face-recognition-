"""
Database module for Real-Time Facial Recognition & Access System
Structured SQLite database with B-tree indexing, WAL concurrency, and transaction management.
"""

import sqlite3
import threading
import logging
from datetime import datetime, timedelta
from typing import List, Dict, Tuple, Optional, Any
from contextlib import contextmanager, nullcontext
from pathlib import Path
from queue import Queue
import os
import uuid

from . import config, migrations
from .auth import Accounts
from .coupons import Coupons
from .fees import Fees
from .meals import Meals
from .people import People, like_pattern

logger = logging.getLogger(__name__)

# ============================================================================
# THREAD-SAFE CONNECTION POOL
# ============================================================================
class DatabasePool:
    """Thread-safe SQLite connection pool with WAL mode optimization."""

    def __init__(self, db_file: str, pool_size: int = 5):
        self.db_file = db_file
        self.pool_size = pool_size
        self.available: Queue = Queue(maxsize=pool_size)
        self.closed = False
        self.memory_uri = f"file:{uuid.uuid4().hex}?mode=memory&cache=shared"

        for _ in range(pool_size):
            conn = self._create_connection()
            self.available.put(conn)

    def _create_connection(self) -> sqlite3.Connection:
        if self.db_file == ":memory:":
            conn = sqlite3.connect(
                self.memory_uri,
                uri=True,
                timeout=config.DATABASE_TIMEOUT,
                isolation_level=config.DATABASE_ISOLATION_LEVEL,
                check_same_thread=False
            )
        else:
            conn = sqlite3.connect(
                self.db_file,
                timeout=config.DATABASE_TIMEOUT,
                isolation_level=config.DATABASE_ISOLATION_LEVEL,
                check_same_thread=False
            )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        # Overwrite deleted rows, so removed face data cannot be recovered from the file.
        conn.execute("PRAGMA secure_delete = ON")

        # Enable Write-Ahead Logging (WAL) for concurrent read/write throughput
        if config.ENABLE_WAL_MODE and self.db_file != ":memory:":
            try:
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA synchronous = NORMAL;")
                conn.execute("PRAGMA busy_timeout = 5000;")
            except Exception as e:
                logger.warning(f"Could not enable WAL mode: {e}")

        return conn

    @contextmanager
    def get_connection(self):
        conn = self.available.get(timeout=config.DB_POOL_TIMEOUT)
        try:
            yield conn
        finally:
            if self.closed:
                conn.close()
            else:
                self.available.put(conn)

    def close_all(self):
        self.closed = True  # Connections still in use close when they are returned.
        while not self.available.empty():
            try:
                conn = self.available.get_nowait()
                conn.close()
            except Exception:
                pass


# ============================================================================
# DATABASE MANAGER
# ============================================================================
class DatabaseManager:
    """High-level database operations for face recognition access control."""

    def __init__(self, db_file: str = None):
        self.db_file = db_file or config.DATABASE_FILE
        # Ensure parent directory exists
        if self.db_file != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(self.db_file)), exist_ok=True)
            
        self.pool = DatabasePool(self.db_file, pool_size=config.DB_POOL_SIZE)
        try:
            self._initialize_schema()
        except BaseException:
            self.pool.close_all()
            raise
        self.people = People(self)
        self.accounts = Accounts(self)
        self.meals = Meals(self)
        self.fees = Fees(self)
        self.coupons = Coupons(self)

    def _initialize_schema(self):
        """Create the tables, converting a database from an older version first."""
        with self.pool.get_connection() as conn:
            migrations.prepare(conn, self.db_file)
            logger.info("Database schema and indexes verified.")

    @contextmanager
    def transaction(self):
        """All changes inside are saved together, or none are."""
        with self.pool.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    def purge_deleted_data(self):
        """Clear deleted face data from everything except the main file, which overwrites it itself."""
        if self.db_file != ":memory:":
            with self.pool.get_connection() as conn:
                # The write-ahead log still holds the old rows until it is emptied.
                if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                    logger.warning("Database busy; deleted face data leaves the WAL file at the next checkpoint.")
        # Older versions copied every face into this file. Nothing reads it any more.
        Path(config.ENCODINGS_FILE).unlink(missing_ok=True)

    # ========================================================================
    # ACCESS LOGGING & TRANSACTIONS
    # ========================================================================
    def log_recognition(self, identity_id: Optional[int], name: str, confidence: float,
                        match_distance: float = 0.0, status: str = 'verified',
                        frame_id: Optional[int] = None, session_id: Optional[str] = None,
                        detection_model: str = config.FACE_MODEL, decision=None, reason=None,
                        action_outcome=None, action_detail=None, event_key=None, conn=None, now=None) -> int:
        """Insert access record, inside the caller's transaction if a connection is given."""
        now = now or datetime.now().isoformat()
        with nullcontext(conn) if conn else self.pool.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO access_log (
                    identity_id, name, timestamp, confidence, frame_id,
                    detection_model, match_distance, session_id, status,
                    decision, reason, action_outcome, action_detail, event_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (identity_id, name, now, confidence, frame_id, detection_model, match_distance, session_id, status,
                  decision, reason, action_outcome, action_detail, event_key))
            return cursor.lastrowid

    def update_action_outcome(self, log_id, outcome, detail=None):
        with self.pool.get_connection() as conn:
            conn.execute("UPDATE access_log SET action_outcome=?, action_detail=? WHERE id=?",
                         (outcome, detail, log_id))

    # Names can repeat, so every record also carries the roll number.
    LOG_QUERY = """SELECT access_log.*, people.roll_number FROM access_log
                   LEFT JOIN people ON people.id = access_log.identity_id"""

    def get_recent_logs(self, limit: int = 50, name: str = None, hours: int = 24, offset: int = 0,
                        decision: str = None, search: str = "") -> List[Dict]:
        """Fetch latest authentication records using indexed timestamp lookup."""
        since_time = (datetime.now() - timedelta(hours=hours)).isoformat()
        query = self.LOG_QUERY + " WHERE access_log.timestamp >= ?"
        params: List[Any] = [since_time]

        if name:
            query += " AND (access_log.name = ? OR people.roll_number = ?)"
            params += [name, name.strip().upper()]

        if decision:
            query += " AND access_log.decision = ?"
            params.append(decision)
        if search.strip():
            query += " AND (access_log.name LIKE ? ESCAPE '\\' OR people.roll_number LIKE ? ESCAPE '\\')"
            params += [like_pattern(search)] * 2

        query += " ORDER BY access_log.timestamp DESC, access_log.id DESC LIMIT ? OFFSET ?"
        params += [limit, offset]

        with self.pool.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def get_logs_by_date_range(self, start_date: str, end_date: str,
                               name: str = None, status: str = None,
                               min_confidence: float = 0.0) -> List[Dict]:
        """Query access logs across date range leveraging composite index."""
        query = self.LOG_QUERY + " WHERE access_log.timestamp >= ? AND access_log.timestamp <= ?"
        params: List[Any] = [start_date, end_date]

        if name:
            query += " AND (access_log.name = ? OR people.roll_number = ?)"
            params += [name, name.strip().upper()]
        if status:
            query += " AND access_log.status = ?"
            params.append(status)
        if min_confidence > 0.0:
            query += " AND confidence >= ?"
            params.append(min_confidence)

        query += " ORDER BY access_log.timestamp ASC"

        with self.pool.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    # ========================================================================
    # STATISTICAL AGGREGATION & SESSIONS
    # ========================================================================
    def get_statistics(self, hours: int = 24) -> Dict[str, Any]:
        """Compute aggregate system metrics over specified time window."""
        since_time = (datetime.now() - timedelta(hours=hours)).isoformat()
        with self.pool.get_connection() as conn:
            cursor = conn.cursor()

            cursor.execute("""
                SELECT 
                    COUNT(*) as total_recognitions,
                    COUNT(DISTINCT identity_id) as unique_identities,
                    AVG(confidence) as avg_confidence,
                    AVG(match_distance) as avg_match_distance,
                    SUM(CASE WHEN status = 'verified' THEN 1 ELSE 0 END) as verified_count,
                    SUM(CASE WHEN status != 'verified' THEN 1 ELSE 0 END) as rejected_count
                FROM access_log
                WHERE timestamp >= ?
            """, (since_time,))
            row = cursor.fetchone()

            total = row['total_recognitions'] or 0
            unique = row['unique_identities'] or 0
            avg_conf = row['avg_confidence'] or 0.0
            avg_dist = row['avg_match_distance'] or 0.0
            verified = row['verified_count'] or 0
            rejected = row['rejected_count'] or 0

            cursor.execute("""SELECT COUNT(DISTINCT person_id) as total_enrolled FROM usable_faces
                              JOIN people ON people.id = person_id WHERE status = 'active'""")
            enrolled = cursor.fetchone()['total_enrolled']

            return {
                'hours_window': hours,
                'total_recognitions': total,
                'unique_identities': unique,
                'avg_confidence': round(avg_conf, 3),
                'avg_match_distance': round(avg_dist, 3),
                'verified_count': verified,
                'rejected_count': rejected,
                'total_enrolled': enrolled,
                'verification_rate': round(verified / total * 100, 1) if total > 0 else 100.0
            }

    def create_session(self, session_id: str) -> str:
        now = datetime.now().isoformat()
        with self.pool.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT OR REPLACE INTO sessions (id, start_time, status)
                VALUES (?, ?, 'active')
            """, (session_id, now))
            conn.commit()
            return session_id

    def mark_interrupted_sessions(self) -> int:
        """Label sessions left open by a crash or power cut; their end time is unknown."""
        with self.pool.get_connection() as conn:
            return conn.execute("UPDATE sessions SET status = 'interrupted' WHERE status = 'active'").rowcount

    def close_session(self, session_id: str):
        now = datetime.now().isoformat()
        with self.pool.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE sessions 
                SET end_time = ?, status = 'closed',
                    total_recognitions = (SELECT COUNT(*) FROM access_log WHERE session_id = ?),
                    unique_identities = (SELECT COUNT(DISTINCT identity_id) FROM access_log WHERE session_id = ?)
                WHERE id = ?
            """, (now, session_id, session_id, session_id))
            conn.commit()

    def log_performance_metric(self, frame_latency_ms: float, recognition_latency_ms: float,
                               fps: float, queue_size: int, memory_mb: float = 0.0,
                               identities_count: int = 0, notes: str = None):
        now = datetime.now().isoformat()
        with self.pool.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO performance_metrics (
                    timestamp, frame_latency_ms, recognition_latency_ms,
                    fps, queue_size, memory_mb, identities_count, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (now, frame_latency_ms, recognition_latency_ms, fps, queue_size, memory_mb, identities_count, notes))
            conn.commit()

    def explain_query(self, query: str, params: Tuple = ()) -> List[Dict]:
        """Explain query plan to verify SQLite index utilization."""
        with self.pool.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"EXPLAIN QUERY PLAN {query}", params)
            return [dict(row) for row in cursor.fetchall()]

    def close(self):
        self.pool.close_all()


# Global Singleton
_db_manager_instance = None
_db_lock = threading.Lock()

def get_db_manager(db_file: str = None) -> DatabaseManager:
    global _db_manager_instance
    with _db_lock:
        if _db_manager_instance is None or (db_file and _db_manager_instance.db_file != db_file):
            _db_manager_instance = DatabaseManager(db_file=db_file)
        return _db_manager_instance


def close_db_manager():
    """Close the shared database, which also moves WAL records into the main file."""
    global _db_manager_instance
    with _db_lock:
        if _db_manager_instance is not None:
            _db_manager_instance.close()
            _db_manager_instance = None
