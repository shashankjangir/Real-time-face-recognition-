"""Stopping the server closes its session, camera, database and log file."""
import importlib
import logging
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from src import config, database
from src.recognition_engine import RecognitionEngine

web = importlib.import_module('src.app')


class ShutdownTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for target, name, value in [
                (config, 'DATABASE_FILE', str(self.root / 'faces.db')),
                (config, 'LOG_FILE', str(self.root / 'access_system.log')),
                (config, 'CAMERA_BACKEND', 'synthetic'),
                (database, '_db_manager_instance', None),
                (web, 'pipeline_initialized', False), (web, 'runtime', None), (web, 'db_manager', None)]:
            self.enterContext(patch.object(target, name, value))
        self.enterContext(patch.object(web, 'stopping', False, create=True))
        self.enterContext(patch.object(RecognitionEngine, 'ensure_model_available'))
        self.enterContext(patch.object(RecognitionEngine, 'detect_and_extract', return_value=[]))

    def sessions(self):
        db = database.DatabaseManager(config.DATABASE_FILE)
        try:
            with db.pool.get_connection() as conn:
                return [tuple(row) for row in conn.execute('SELECT status, end_time IS NOT NULL FROM sessions ORDER BY rowid')]
        finally:
            db.close()

    def check_clean_stop(self, **run):
        with patch.object(web.app, 'run', **run) as server:
            web.run_server()
        server.assert_called_once()
        self.assertFalse(web.pipeline_initialized)
        names = {thread.name for thread in threading.enumerate()}
        self.assertFalse(names & {'FrameProducer', 'SharedJPEGEncoder', 'CameraAcquisitionThread'})
        self.assertFalse((self.root / 'faces.db-wal').exists(), 'records were left outside faces.db')
        self.assertIn('Threaded frame acquisition started', Path(config.LOG_FILE).read_text(encoding='utf-8'))
        self.assertFalse([h for h in logging.getLogger().handlers if getattr(h, 'baseFilename', '') == config.LOG_FILE])
        self.assertEqual(self.sessions(), [('closed', 1)])

    def test_normal_return_stops_everything(self):
        self.check_clean_stop()

    def test_interrupt_stops_everything(self):
        self.check_clean_stop(side_effect=KeyboardInterrupt)

    def test_late_request_cannot_restart_the_camera(self):
        self.check_clean_stop()
        self.assertEqual(web.app.test_client().get('/health').status_code, 503)
        self.assertFalse(web.pipeline_initialized)

    def test_sessions_lost_to_a_crash_are_marked(self):
        db = database.DatabaseManager(config.DATABASE_FILE)
        db.create_session('crashed')
        db.close()
        with patch.object(web.app, 'run'):
            web.run_server()
        self.assertEqual(self.sessions(), [('interrupted', 0), ('closed', 1)])


if __name__ == '__main__':
    unittest.main()
