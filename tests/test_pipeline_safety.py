import unittest
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch
import numpy as np
from src import recognition_engine as recognition
from src.recognition_engine import RecognitionEngine, RecognizedFace, FaceBox
from src.camera import CameraManager, Picamera2Backend
from src.database import DatabaseManager
from helpers import add_person


class PipelineSafetyTests(unittest.TestCase):
    def setUp(self):
        self.db = DatabaseManager(':memory:')
        self.addCleanup(self.db.close)
        self.encoding = np.ones(512, dtype=np.float64)
        self.alice = add_person(self.db, 'Alice', self.encoding)

    def face(self, matched=True):
        return RecognizedFace(FaceBox(0, 10, 10, 0), self.encoding, 'Alice' if matched else 'Unknown',
                              .44, .40 if matched else .55, matched, self.alice if matched else None)

    def test_failed_face_save_changes_nothing(self):
        with self.db.pool.get_connection() as conn:
            conn.execute("CREATE TRIGGER reject_photo BEFORE INSERT ON person_photos BEGIN SELECT RAISE(ABORT, 'test failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.people.add_face(self.alice, self.encoding, photo=b'jpeg')
        self.assertEqual(self.db.people.get(self.alice)['faces'], 1)

    def test_foreign_keys_on_every_connection_and_delete_behavior(self):
        connections = [self.db.pool.available.get() for _ in range(self.db.pool.pool_size)]
        try:
            for conn in connections:
                self.assertEqual(conn.execute('PRAGMA foreign_keys').fetchone()[0], 1)
        finally:
            for conn in connections:
                self.db.pool.available.put(conn)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.log_recognition(999, 'Invalid', .5)
        self.db.log_recognition(self.alice, 'Alice', .8)
        self.db.people.delete(self.alice)
        with self.db.pool.get_connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM face_templates').fetchone()[0], 0)
        self.assertIsNone(self.db.get_recent_logs()[0]['identity_id'])

    def test_no_face_returns_empty_without_encoding(self):
        with patch.object(recognition.face_model, 'problem', return_value=None), patch.object(recognition.face_model, 'find_faces', return_value=[]), patch.object(recognition.face_model, 'encode') as encode:
            self.assertEqual(RecognitionEngine(self.db).detect_and_extract(np.zeros((20,20,3),dtype=np.uint8)), [])
        encode.assert_not_called()

    def test_model_missing_and_failure_are_explicit(self):
        engine = RecognitionEngine(self.db)
        with patch.object(recognition.face_model, 'problem', return_value='The face models are missing.'), self.assertRaisesRegex(RuntimeError, 'missing'):
            engine.detect_and_extract(None)
        with patch.object(recognition.face_model, 'problem', return_value=None), patch.object(recognition.face_model, 'find_faces', side_effect=OSError('broken model')), self.assertRaisesRegex(RuntimeError, 'detection failed'):
            engine.detect_and_extract(np.zeros((20,20,3),dtype=np.uint8))

    def test_picamera_preserves_bgr_channels(self):
        backend = Picamera2Backend()
        backend.picam2 = Mock()
        expected = np.array([[[1,2,250]]], dtype=np.uint8)
        backend.picam2.capture_array.return_value = expected
        ok, actual = backend.read()
        self.assertTrue(ok)
        np.testing.assert_array_equal(actual, expected)

    def test_camera_failure_never_falls_back_to_simulation(self):
        with patch('src.camera.Picamera2Backend.start', side_effect=RuntimeError('missing')), patch('src.camera.OpenCVBackend.start', side_effect=RuntimeError('missing')), patch('src.camera.SyntheticBackend.start') as synthetic:
            for backend in ('auto', 'picamera2', 'opencv'):
                with self.assertRaises(RuntimeError):
                    CameraManager(backend)
            synthetic.assert_not_called()

    def test_runtime_camera_failure_clears_frame(self):
        backend = Mock()
        backend.read.return_value = (False, None)
        with patch.object(CameraManager, '_initialize_backend', return_value=backend):
            manager = CameraManager()
        manager.latest_frame = np.ones((2,2,3))
        manager.running = True
        with patch.object(manager, '_reopen', side_effect=lambda: setattr(manager, 'running', False)):
            manager._capture_loop()
        with self.assertRaises(RuntimeError):
            manager.get_frame()
        self.assertIsNone(manager.latest_frame)

    def test_health_reports_model_failure(self):
        from src import app as web
        with patch.object(web, 'pipeline_initialized', False), patch.object(RecognitionEngine, 'ensure_model_available', side_effect=RuntimeError('model missing')):
            response = web.app.test_client().get('/health')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()['status'], 'unhealthy')

    def test_overlay_does_not_revert_to_older_frame(self):
        from src.recognition_engine import AnnotationOverlay
        overlay = AnnotationOverlay()
        overlay.update([], frame_id=2)
        overlay.update([self.face()], frame_id=1)
        self.assertEqual(overlay.get_active_faces(), [])

