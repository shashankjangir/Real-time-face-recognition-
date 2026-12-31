"""SCRFD and ArcFace arithmetic, and moving stored faces to the new model."""
import re
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src import config, face_model
from src.database import DatabaseManager
from src.enroll import convert_old_faces
from helpers import memory_db

ROOT = Path(__file__).resolve().parents[1]


def detector_output(*faces):
    """What SCRFD returns for faces given as (stride, column, row, anchor, score)."""
    outputs = []
    for width in (1, 4, 10):
        for stride in face_model.STRIDES:
            outputs.append(np.zeros(((config.DETECTION_SIZE // stride) ** 2 * 2, width), dtype=np.float32))
    for stride, column, row, anchor, score in faces:
        level = face_model.STRIDES.index(stride)
        place = (row * (config.DETECTION_SIZE // stride) + column) * 2 + anchor
        outputs[level][place] = score
        outputs[level + 3][place] = (2, 3, 2, 3)  # Left, top, right, bottom, in strides
        outputs[level + 6][place] = (-1, -1, 1, -1, 0, 0, -1, 1, 1, 1)
    return outputs


class FaceModelTests(unittest.TestCase):
    def run_model(self, outputs, height=480, width=640):
        session = Mock()
        session.run.return_value = outputs
        session.get_inputs.return_value = [Mock()]
        with patch.object(face_model, '_load', return_value=(session, None)):
            return face_model.find_faces(np.zeros((height, width, 3), dtype=np.uint8))

    def test_boxes_and_landmarks_are_placed_correctly(self):
        face, = self.run_model(detector_output((16, 20, 10, 1, .9)))
        self.assertEqual(face.box, (160 - 48, 320 + 32, 160 + 48, 320 - 32))
        np.testing.assert_allclose(face.landmarks[0], (320 - 16, 160 - 16))
        np.testing.assert_allclose(face.landmarks[2], (320, 160))
        large, = self.run_model(detector_output((16, 20, 10, 1, .9)), 960, 1280)
        self.assertEqual(large.box, tuple(2 * side for side in face.box))

    def test_duplicates_uncertain_and_tiny_faces_are_dropped(self):
        same = self.run_model(detector_output((16, 20, 10, 0, .8), (16, 20, 10, 1, .9), (16, 5, 10, 0, .7)))
        self.assertEqual([round(face.score, 1) for face in same], [.9, .7])
        self.assertEqual(self.run_model(detector_output((16, 20, 10, 0, .4))), [])
        self.assertEqual(self.run_model(detector_output()), [])
        with patch.object(config, 'MIN_FACE_SIZE', 80):
            self.assertEqual(self.run_model(detector_output((16, 20, 10, 0, .9))), [])

    def test_boxes_stay_inside_the_picture(self):
        face, = self.run_model(detector_output((32, 0, 0, 0, .9)))
        self.assertEqual(face.box, (0, 64, 96, 0))

    def test_alignment_undoes_turn_size_and_position(self):
        angle = np.deg2rad(25)
        turn = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
        moved = face_model.FACE_TEMPLATE @ turn.T * 1.7 + (40, -12)
        matrix = face_model.alignment(moved)
        np.testing.assert_allclose(moved @ matrix[:, :2].T + matrix[:, 2], face_model.FACE_TEMPLATE, atol=1e-3)
        with self.assertRaises(RuntimeError):
            face_model.alignment(np.ones((5, 2)))

    def test_missing_or_changed_files_are_refused(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(config, 'MODELS_DIR', Path(folder)), patch.object(face_model, '_sessions', None), patch.object(face_model, 'onnxruntime', Mock()):
            self.assertIn('get_models.py', face_model.problem())
            for name, _ in (face_model.DETECTOR, face_model.RECOGNISER):
                (Path(folder) / name).write_bytes(b'something else')
            self.assertIsNone(face_model.problem())
            with self.assertRaisesRegex(RuntimeError, 'damaged'):
                face_model.find_faces(np.zeros((10, 10, 3), dtype=np.uint8))

    @unittest.skipIf(face_model.problem(), 'needs the real models')
    def test_real_models_load_and_agree_with_themselves_under_load(self):
        frames = [cv2.GaussianBlur(np.random.RandomState(n).randint(0, 255, (480, 640, 3), dtype=np.uint8), (9, 9), 0) for n in range(4)]
        landmarks = face_model.FACE_TEMPLATE * 2 + 100
        expected = [face_model.encode(frame, landmarks) for frame in frames]
        self.assertEqual(expected[0].shape, (512,))
        self.assertAlmostEqual(float(np.linalg.norm(expected[0])), 1, places=5)
        self.assertEqual(face_model.find_faces(frames[0]), [])
        with ThreadPoolExecutor(4) as pool:
            for number, vector in enumerate(pool.map(lambda n: face_model.encode(frames[n % 4], landmarks), range(24))):
                np.testing.assert_allclose(vector, expected[number % 4], atol=1e-5)

    def test_nothing_in_the_station_uses_dlib(self):
        files = [*ROOT.glob('*.py'), *ROOT.glob('*.txt'), *(ROOT / 'scripts').rglob('*.py'), *(ROOT / 'src').rglob('*.py'),
                 *(ROOT / 'src').rglob('*.html'), *(ROOT / 'src').rglob('*.js')]
        for path in files:
            self.assertIsNone(re.search(r'import (dlib|face_recognition)|from (dlib|face_recognition)|^(dlib|face.recognition)==', path.read_text(encoding='utf-8'), re.M), path)


class OldFaceTests(unittest.TestCase):
    def setUp(self):
        self.db = memory_db(self)
        self.photo = cv2.imencode('.jpg', np.full((64, 64, 3), 128, dtype=np.uint8))[1].tobytes()
        self.ids = [self.db.people.add(name, name) for name in ('Photo', 'NoPhoto', 'Unclear', 'New')]
        with self.db.transaction() as conn:
            for person in self.ids[:3]:
                conn.execute("INSERT INTO face_templates (person_id, encoding, source, created_at) VALUES (?, ?, 'camera', '')",
                             (person, np.ones(128).tobytes()))
            for person in (self.ids[0], self.ids[2]):
                conn.execute('INSERT INTO person_photos (person_id, jpeg) VALUES (?, ?)', (person, self.photo))
        self.db.people.add_face(self.ids[3], np.eye(512)[5])

    def test_old_faces_never_take_part_in_matching(self):
        self.assertEqual([row['person_id'] for row in self.db.people.templates()], [self.ids[3]])
        self.assertEqual(self.db.people.get(self.ids[0])['faces'], 0)
        self.assertEqual(self.db.people.search(show='no_face')[1], 3)
        self.assertEqual(self.db.people.face_warnings(self.ids[0], np.eye(512)[0]), [])

    def test_conversion_uses_the_photo_and_names_who_is_missing(self):
        engine = Mock()
        engine.detect_and_extract.side_effect = [[(None, np.eye(512)[1])], []]
        self.assertEqual(convert_old_faces(self.db, engine), (1, ['NoPhoto', 'Unclear']))
        self.assertEqual([self.db.people.get(person)['faces'] for person in self.ids], [1, 0, 0, 1])
        self.assertEqual(self.db.people.old_faces(), [])
        self.assertEqual(self.db.people.get(self.ids[2])['has_photo'], 1)
        self.assertEqual(convert_old_faces(self.db, engine), (0, []))

    def test_a_failing_model_keeps_the_old_faces(self):
        engine = Mock()
        engine.detect_and_extract.side_effect = RuntimeError('model broken')
        with self.assertRaises(RuntimeError):
            convert_old_faces(self.db, engine)
        self.assertEqual(len(self.db.people.old_faces()), 3)

    def test_version_five_database_is_backed_up_and_upgraded(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db = DatabaseManager(str(folder / 'faces.db'))
        person = db.people.add('Asha', 'A1')
        with db.pool.get_connection() as conn:
            conn.execute('DROP VIEW usable_faces')
            conn.execute('ALTER TABLE face_templates DROP COLUMN model')
            conn.execute("INSERT INTO face_templates (person_id, encoding, source, created_at) VALUES (?, ?, 'camera', '')", (person, np.ones(128).tobytes()))
            conn.execute('PRAGMA user_version = 5')
        db.close()
        for _ in range(2):
            db = DatabaseManager(str(folder / 'faces.db'))
            self.assertEqual((db.people.old_faces(), db.people.get(person)['faces']), ([person], 0))
            db.close()
        self.assertEqual(len(list((folder / 'backups').iterdir())), 1)


if __name__ == '__main__':
    unittest.main()
