"""Enrollment rejects invalid captures and requires administrator credentials."""
import importlib
import io
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src import config
from src.camera import SyntheticBackend
from src.enroll import assess_face_quality
from src.recognition_engine import FaceBox, RecognitionEngine
from helpers import add_person, memory_db, sign_in

web = importlib.import_module('src.app')
recognition = importlib.import_module('src.recognition_engine')


class EnrollmentTests(unittest.TestCase):
    def setUp(self):
        self.client = web.app.test_client()
        self.frame = np.random.RandomState(42).randint(70, 190, (160, 160, 3), dtype=np.uint8)
        self.box = FaceBox(10, 150, 150, 10)
        self.embedding = np.ones(512, dtype=np.float32) / np.sqrt(512)
        self.camera = Mock()
        self.camera.backend = object()
        self.camera.get_frame.return_value = self.frame
        self.engine = Mock()
        self.engine.detect_and_extract.return_value = [(self.box, self.embedding)]
        self.init = self.enterContext(patch.object(web, 'initialize_pipeline'))
        self.enterContext(patch.object(web, 'camera_manager', self.camera))
        self.enterContext(patch.object(web, 'recognition_engine', self.engine))
        self.db = memory_db(self)
        self.enterContext(patch.object(web, 'get_db_manager', return_value=self.db))
        self.person = self.db.people.add('Alice', '2021CS101')
        sign_in(self.client, self.db)

    def post(self, **request):
        return self.client.post(f'/api/people/{self.person}/faces', **(request or {'json': {}}))

    def faces(self):
        return self.db.people.get(self.person)['faces']

    def test_only_admins_can_enroll(self):
        sign_in(self.client, self.db, 'staff')
        self.assertEqual(self.post().status_code, 403)
        self.client.delete_cookie('station_login')
        self.assertEqual(self.post().status_code, 401)
        self.init.assert_not_called()

    def test_missing_frame(self):
        self.camera.get_frame.return_value = None
        self.assertEqual(self.post().status_code, 422)
        self.assertEqual(self.faces(), 0)

    def test_missing_or_multiple_faces(self):
        for detections in ([], [(self.box, self.embedding)] * 2):
            self.engine.detect_and_extract.return_value = detections
            self.assertEqual(self.post().status_code, 422)
        self.assertEqual(self.faces(), 0)

    def test_low_quality(self):
        self.camera.get_frame.return_value = np.full((160, 160, 3), 128, dtype=np.uint8)
        self.assertEqual(self.post().status_code, 422)
        self.assertEqual(self.faces(), 0)

    def test_invalid_embeddings(self):
        for embedding in (np.zeros(512), np.ones(511), np.full(512, np.nan)):
            self.engine.detect_and_extract.return_value = [(self.box, embedding)]
            self.assertEqual(self.post().status_code, 422)
        self.assertEqual(self.faces(), 0)

    def test_success_persists_measured_quality_and_photo(self):
        response = self.post()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()['quality'], assess_face_quality(self.frame, self.box))
        self.assertEqual(self.faces(), 1)
        self.engine.detect_and_extract.assert_called_once_with(self.frame, strict=True)
        self.engine.reload_identities.assert_called_once()
        photo = self.client.get(f'/api/people/{self.person}/photo')
        self.assertEqual((photo.status_code, photo.data[:2]), (200, b'\xff\xd8'))
        self.assertEqual(photo.headers['Cache-Control'], 'no-store')

    def test_uploaded_photo_works_without_a_camera(self):
        self.init.side_effect = RuntimeError('no camera')
        ok, png = cv2.imencode('.png', self.frame)
        response = self.post(data={'photo': (io.BytesIO(png.tobytes()), 'id.png')})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.post(data={'photo': (io.BytesIO(b'not a photo'), 'id.png')}).status_code, 422)
        self.assertEqual(self.faces(), 1)

    def test_face_like_someone_else_needs_confirmation(self):
        other = add_person(self.db, 'Alice', np.ones(512), '2021CS999')
        response = self.post()
        self.assertEqual(response.status_code, 409)
        self.assertIn('2021CS999', response.get_json()['message'])
        self.assertEqual(self.faces(), 0)
        self.assertEqual(response.get_json()['similar']['roll_number'], '2021CS999')
        self.assertTrue(response.get_json()['capture'].startswith('data:image/jpeg;base64,/9j/'))
        token = response.get_json()['confirm']
        # Someone else steps in front of the camera; the questioned face is what gets saved.
        self.engine.detect_and_extract.return_value = [(self.box, -self.embedding)]
        self.assertEqual(self.client.post(f'/api/people/{other}/faces', json={'confirm': token}).status_code, 400)
        self.assertEqual(self.post(json={'confirm': token}).status_code, 201)
        self.assertEqual(self.post(json={'confirm': token}).status_code, 400)
        saved = np.frombuffer([row for row in self.db.people.templates() if row['person_id'] == self.person][0]['encoding'])
        self.assertAlmostEqual(float(saved @ self.embedding), 1, places=5)

    def test_different_face_for_the_same_person_is_questioned(self):
        self.assertEqual(self.post().status_code, 201)
        self.engine.detect_and_extract.return_value = [(self.box, -self.embedding)]
        response = self.post()
        self.assertEqual(response.status_code, 409)
        self.assertIn('earlier photos', response.get_json()['message'])

    def test_no_more_than_the_maximum(self):
        for _ in range(config.MAX_FACES_PER_PERSON):
            self.assertEqual(self.post().status_code, 201)
        self.assertEqual(self.post().status_code, 400)
        self.assertEqual(self.client.delete(f'/api/people/{self.person}/faces').status_code, 200)
        self.assertEqual(self.faces(), 0)
        self.assertEqual(self.client.get(f'/api/people/{self.person}/photo').status_code, 404)

    def test_synthetic_camera_is_rejected(self):
        self.camera.backend = SyntheticBackend()
        self.assertEqual(self.post().status_code, 503)
        self.assertEqual(self.faces(), 0)

    def test_model_failure(self):
        self.engine.detect_and_extract.side_effect = RuntimeError('Model unavailable')
        self.assertEqual(self.post().status_code, 503)
        self.assertEqual(self.faces(), 0)

    def test_strict_detector_never_uses_fallback(self):
        engine = RecognitionEngine.__new__(RecognitionEngine)
        engine.opencv_extractor = Mock()
        with patch.object(recognition.face_model, 'problem', return_value='missing'):
            with self.assertRaises(RuntimeError):
                engine.detect_and_extract(self.frame, strict=True)
        with patch.object(recognition.face_model, 'problem', return_value=None), patch.object(recognition.face_model, 'encode') as encode, patch.object(recognition.face_model, 'find_faces') as find:
            for faces in ([], [Mock()] * 2):
                find.return_value = faces
                with self.assertRaises(ValueError):
                    engine.detect_and_extract(self.frame, strict=True)
            encode.assert_not_called()
        engine.opencv_extractor.detect_face_boxes.assert_not_called()

    def test_shared_validation_for_image_enrollment(self):
        with patch('src.enroll.os.path.exists', return_value=True), patch('src.enroll.cv2.imread', return_value=self.frame), patch('src.enroll.RecognitionEngine', return_value=self.engine):
            self.engine.detect_and_extract.return_value = []
            from src.enroll import enroll_from_image_file
            self.assertFalse(enroll_from_image_file('photo.jpg', 'Alice', '2021CS101', self.db))
        self.assertEqual(self.faces(), 0)


if __name__ == '__main__':
    unittest.main()
