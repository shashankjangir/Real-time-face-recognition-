"""A lost camera blocks recognition while it is gone and recovers without a restart."""
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src import config
from src.camera import CameraManager
from src.database import DatabaseManager
from src.recognition_engine import RecognitionEngine
from src.runtime import RecognitionRuntime

FRAME = np.zeros((50, 50, 3), dtype=np.uint8)


class FlakyBackend:
    """Reads frames until told to fail; reopening works only when allowed."""
    def __init__(self):
        self.broken = False
        self.can_reopen = True
        self.starts = self.stops = 0

    def start(self):
        self.starts += 1
        if not self.can_reopen:
            raise RuntimeError('unplugged')

    def read(self):
        time.sleep(.002)
        return (False, None) if self.broken else (True, FRAME)

    def stop(self):
        self.stops += 1
        self.broken = self.broken and not self.can_reopen


def wait_for(condition, seconds=3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(.005)
    return False


class CameraRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(config, 'CAMERA_RETRY_SECONDS', .02, create=True))
        self.backend = FlakyBackend()
        with patch.object(CameraManager, '_initialize_backend', return_value=self.backend):
            self.camera = CameraManager()
        self.addCleanup(self.camera.stop)

    def test_one_failed_read_recovers(self):
        self.camera.start()
        self.assertTrue(wait_for(lambda: self.camera.frame_count > 0))
        self.backend.broken = True
        self.assertTrue(wait_for(lambda: self.backend.starts > 0), 'camera was not reopened')
        count = self.camera.frame_count
        self.assertTrue(wait_for(lambda: self.camera.frame_count > count), 'no new frames')
        self.assertIsNone(self.camera.last_error)
        self.assertIsNotNone(self.camera.get_frame())

    def test_no_old_frame_is_served_during_an_outage(self):
        self.camera.start()
        self.assertTrue(wait_for(lambda: self.camera.frame_count > 0))
        self.backend.can_reopen, self.backend.broken = False, True
        self.assertTrue(wait_for(lambda: self.backend.starts >= 2), 'camera was not retried')
        self.assertIsNone(self.camera.latest_frame)
        with self.assertRaises(RuntimeError):
            self.camera.get_frame()

    def test_stop_does_not_wait_for_the_retry_delay(self):
        with patch.object(config, 'CAMERA_RETRY_SECONDS', 30, create=True):
            self.backend.broken = True
            self.camera.start()
            self.assertTrue(wait_for(lambda: self.camera.last_error))
            started = time.monotonic()
            self.camera.stop()
            self.assertLess(time.monotonic() - started, 1)
            self.assertFalse(self.camera.thread.is_alive())

    def test_runtime_resumes_after_an_outage(self):
        db = DatabaseManager(':memory:')
        self.addCleanup(db.close)
        engine = RecognitionEngine(db)
        engine.ensure_model_available = Mock()
        engine.process_frame = Mock(return_value=[])
        runtime = RecognitionRuntime(engine, self.camera)
        self.addCleanup(runtime.stop)
        with patch.object(config, 'FRAME_SKIP', 1):
            runtime.start()
            self.assertTrue(wait_for(lambda: runtime.jpeg is not None))
            viewer = runtime.stream()
            next(viewer)
            self.backend.can_reopen, self.backend.broken = False, True
            self.assertTrue(wait_for(lambda: self.camera.last_error and runtime.jpeg is None))
            with self.assertRaises(RuntimeError):
                runtime.check_health()
            ended = threading.Thread(target=lambda: list(viewer), daemon=True)
            ended.start()
            ended.join(3)
            self.assertFalse(ended.is_alive(), 'a frozen picture stayed on screen')
            time.sleep(.1)
            outages = [row for row in db.get_recent_logs() if row['reason'] == 'camera_unavailable']
            self.assertEqual(len(outages), 1)

            before = runtime.snapshot()['counts']['completed']
            self.backend.can_reopen, self.backend.broken = True, False
            self.assertTrue(wait_for(lambda: runtime.snapshot()['counts']['completed'] > before), 'recognition did not resume')
            self.assertTrue(wait_for(lambda: runtime.jpeg is not None))
            runtime.check_health()
            self.assertIsNone(runtime.coordinator.failure)


if __name__ == '__main__':
    unittest.main()
