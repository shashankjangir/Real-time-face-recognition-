"""Jobs that run by themselves: clearing old photos and the daily backup."""
import logging
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from . import config

logger = logging.getLogger(__name__)


def daily_backup(db, moment=None):
    """Copy the database once a day. SQLite makes the copy, so it is complete even while running."""
    if not config.BACKUP_DIR:
        return None
    folder = Path(config.BACKUP_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'station-{moment or datetime.now():%Y%m%d}.db'
    if path.exists():
        return None
    partial = path.with_suffix('.partial')
    partial.unlink(missing_ok=True)
    copy = sqlite3.connect(partial)
    try:
        with db.pool.get_connection() as conn:
            conn.backup(copy)
        copy.execute('PRAGMA journal_mode = DELETE')
        if copy.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise RuntimeError('The backup copy is damaged.')
    finally:
        copy.close()
    partial.replace(path)
    for old in sorted(folder.glob('station-????????.db'))[:-config.BACKUPS_KEPT]:
        old.unlink()
    logger.info('Daily backup saved to %s', path)
    return path


def run_once(db):
    for job in (lambda: db.meals.clear_old_photos(config.MEAL_PHOTO_DAYS, config.ATTEMPT_DAYS), lambda: daily_backup(db)):
        try:
            job()
        except Exception:
            logger.exception('A housekeeping job failed; it is tried again in an hour')


def start(db):
    """Run now and then every hour. Set the returned event to stop."""
    stop = threading.Event()

    def loop():
        run_once(db)
        while not stop.wait(3600):
            run_once(db)
    thread = threading.Thread(target=loop, name='Housekeeping', daemon=True)
    thread.start()
    return stop, thread
