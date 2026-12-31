"""Deleting or closing a person removes every stored copy of their face."""
import contextlib
import importlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

import enroll as command
from src import config
from src.access import DecisionCoordinator
from src.database import DatabaseManager
from src.meals import Meals
from src.recognition_engine import FaceBox, RecognitionEngine, RecognizedFace
from helpers import sign_in

web = importlib.import_module('src.app')


class DeletionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(config, 'ENCODINGS_FILE', str(self.root / 'encodings.pkl')))
        self.db = DatabaseManager(str(self.root / 'faces.db'))
        self.addCleanup(self.db.close)
        self.face = np.random.RandomState(3).randn(512)
        self.alice = self.db.people.add('Alice', '2021CS101')
        self.db.people.add_face(self.alice, self.face, photo=b'a photo of alice')
        self.db.people.set_pin(self.alice, '4826')
        self.template = self.db.people.templates()[0]['encoding']

    def stored_in(self, data):
        return [path.name for path in self.root.iterdir() if data in path.read_bytes()]

    def test_no_file_still_contains_the_face(self):
        for remove in ('close', 'delete'):
            with self.subTest(remove=remove):
                self.setUp()
                (self.root / 'encodings.pkl').write_bytes(b'left by an older version' + self.template)
                self.assertTrue(self.stored_in(self.template))
                self.assertTrue(getattr(self.db.people, remove)(self.alice))
                self.assertEqual(self.stored_in(self.template), [])
                self.assertEqual(self.stored_in(b'a photo of alice'), [])

    def test_closing_keeps_the_person_but_not_the_pin(self):
        self.db.people.close(self.alice)
        person = self.db.people.get(self.alice)
        self.assertEqual((person['status'], person['faces'], person['has_pin'], person['has_photo']), ('closed', 0, 0, 0))
        self.assertIsNone(self.db.people.check_pin('2021CS101', '4826'))
        self.assertTrue(self.db.people.reopen(self.alice))

    def test_web_deletion_needs_an_admin_and_updates_recognition(self):
        engine = RecognitionEngine(self.db)
        self.assertTrue(engine.match_embedding(self.face)[0])
        client = web.app.test_client()
        url = f'/api/people/{self.alice}'
        with patch.object(web, 'get_db_manager', return_value=self.db), patch.object(web, 'recognition_engine', engine), patch.object(web, 'runtime', None):
            sign_in(client, self.db, 'staff')
            self.assertEqual(client.delete(url).status_code, 403)
            self.assertEqual(client.post(url + '/close').status_code, 403)
            sign_in(client, self.db)
            self.assertEqual(client.delete(url).status_code, 200)
            self.assertEqual(client.delete(url).status_code, 404)
        self.assertFalse(engine.match_embedding(self.face)[0])

    def test_match_in_progress_for_a_removed_person_is_denied(self):
        for remove in ('close', 'delete'):
            self.setUp()
            action = Mock()
            coordinator = DecisionCoordinator(self.db, action)
            face = RecognizedFace(FaceBox(0, 9, 9, 0), self.face, 'Alice', .9, .01, True, self.alice)
            getattr(self.db.people, remove)(self.alice)
            with patch.object(Meals, 'meal_at', return_value='lunch'):
                coordinator.apply_frame([face], 1, 'test')
            self.assertEqual(face.decision, 'deny')
            self.assertEqual(self.db.meals.today()['counts'], dict(breakfast=0, lunch=0, dinner=0))
            action.assert_not_called()

    def test_command_never_guesses_between_people_with_one_name(self):
        self.db.people.add('Alice', '2021CS102')
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(command.delete(self.db, 'Alice'), 1)
            self.assertIn('2021CS102', output.getvalue())
            self.assertEqual(command.delete(self.db, '2021cs101'), 0)
            self.assertEqual(command.delete(self.db, 'Alice'), 0)
            self.assertEqual(command.delete(self.db, 'Alice'), 1)


if __name__ == '__main__':
    unittest.main()
