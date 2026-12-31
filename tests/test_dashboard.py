"""Dashboard delivery, diagnostic authorization and supported autofocus controls."""
import importlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import numpy as np
from src import config
from src.camera import Picamera2Backend, SyntheticBackend
from src.enroll import face_quality_report, assess_face_quality
from src.recognition_engine import FaceBox
from helpers import memory_db, sign_in
web = importlib.import_module('src.app')


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.client = web.app.test_client()
        self.frame = np.full((120,120,3), 128, dtype=np.uint8)
        self.box = FaceBox(0,120,120,0)
        self.camera = Mock(backend=object())
        self.camera.get_frame.return_value = self.frame
        self.engine = Mock()
        self.engine.detect_and_extract.return_value = [(self.box, np.ones(512))]
        self.init = self.enterContext(patch.object(web, 'initialize_pipeline'))
        self.enterContext(patch.object(web, 'camera_manager', self.camera))
        self.enterContext(patch.object(web, 'recognition_engine', self.engine))
        self.db = memory_db(self)
        self.enterContext(patch.object(web, 'get_db_manager', return_value=self.db))
        sign_in(self.client, self.db)

    def quality(self):
        return self.client.post('/api/enrollment/quality')

    def test_dashboard_renders_without_camera_and_assets_are_local(self):
        self.assertEqual(self.client.get('/').headers['Location'], '/staff')
        response = self.client.get('/history')
        self.assertEqual(response.status_code, 200)
        self.init.assert_not_called()
        self.assertIn(b'Name or roll number', response.data)
        self.assertNotIn(b'fonts.googleapis.com', response.data)
        for path in ['/static/station.css','/static/door.js','/static/staff.js','/static/history.js','/static/settings.js','/static/speech.js','/static/station.js','/static/people.js','/static/accounts.js','/static/fonts/inter-latin.woff2']:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            response.close()

    def test_quality_requires_administrator_before_camera_access(self):
        sign_in(self.client, self.db, 'staff')
        self.assertEqual(self.quality().status_code, 403)
        self.client.delete_cookie('station_login')
        self.assertEqual(self.quality().status_code, 401)
        self.init.assert_not_called()

    def test_report_explains_blur_without_lowering_threshold(self):
        report = self.quality().get_json()
        self.assertEqual(report['score'], .6)
        self.assertEqual(report['threshold'], .7)
        self.assertFalse(report['ready'])
        self.assertEqual(report['components']['sharpness']['value'], 0)
        self.assertEqual(report['components']['brightness']['score'], 1)
        self.assertEqual(report['components']['size']['score'], 1)
        self.assertIn('Sharpness', report['guidance'][0])

    def test_report_uses_same_score_as_enrollment(self):
        frame = np.random.default_rng(4).integers(70,190,(120,120,3),dtype=np.uint8)
        report = face_quality_report(frame, self.box)
        self.assertEqual(report['score'], assess_face_quality(frame, self.box))
        self.assertTrue(report['ready'])

    def test_diagnostics_reject_missing_multiple_and_simulated_faces(self):
        for faces in ([], [(self.box,np.ones(512))]*2):
            self.engine.detect_and_extract.return_value = faces
            result = self.quality().get_json()
            self.assertFalse(result['ready'])
            self.assertIsNone(result['score'])
            self.assertEqual(result['face_count'], len(faces))
        self.camera.backend = SyntheticBackend()
        self.assertEqual(self.quality().status_code, 503)

    def test_missing_frame_and_model_failure_are_reported(self):
        self.camera.get_frame.return_value = None
        self.assertEqual(self.quality().status_code, 503)
        self.camera.get_frame.return_value = self.frame
        self.engine.detect_and_extract.side_effect = RuntimeError('Model failed')
        self.assertEqual(self.quality().status_code, 503)

    def test_brightness_and_size_guidance(self):
        for brightness in (10,250):
            report = face_quality_report(np.full((50,50,3),brightness,dtype=np.uint8),FaceBox(0,50,50,0))
            self.assertTrue(any('dark' in tip or 'bright' in tip for tip in report['guidance']))
            self.assertTrue(any('small' in tip for tip in report['guidance']))

    def test_continuous_focus_only_when_camera_supports_it(self):
        for supported in (True, False):
            camera = Mock()
            camera.camera_controls = {'AfMode': (0,2,0)} if supported else {}
            module = SimpleNamespace(Picamera2=Mock(return_value=camera))
            libcamera = SimpleNamespace(controls=SimpleNamespace(AfModeEnum=SimpleNamespace(Continuous=2)))
            with patch.dict(sys.modules, {'picamera2':module, 'libcamera':libcamera}):
                backend = Picamera2Backend()
                backend.start()
                self.assertEqual(backend.autofocus_enabled, supported)
            if supported: camera.set_controls.assert_called_once_with({'AfMode':2})
            else: camera.set_controls.assert_not_called()

    def test_camera_enables_supported_automatic_exposure_controls(self):
        camera = Mock()
        camera.camera_controls = {'AeEnable': (False,True,True), 'AwbEnable': (False,True,True)}
        module = SimpleNamespace(Picamera2=Mock(return_value=camera))
        with patch.dict(sys.modules, {'picamera2':module}):
            Picamera2Backend().start()
        camera.set_controls.assert_called_once_with({'AeEnable':True, 'AwbEnable':True})
