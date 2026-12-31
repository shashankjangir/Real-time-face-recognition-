"""Staff can turn the camera off and on without restarting the station."""
import importlib
import threading
import unittest
from unittest.mock import patch

from src import config
from src.meals import Meals
from src.recognition_engine import RecognitionEngine
from helpers import memory_db, sign_in

web = importlib.import_module('src.app')


class CameraSwitchTests(unittest.TestCase):
    def setUp(self):
        self.db = memory_db(self)
        for name, value in (('pipeline_initialized', False), ('runtime', None), ('coordinator', None), ('camera_off', False),
                            ('camera_retry_at', 0.0), ('stopping', False), ('camera_manager', None), ('recognition_engine', None), ('db_manager', None)):
            self.enterContext(patch.object(web, name, value))
        self.enterContext(patch.object(web, 'get_db_manager', return_value=self.db))
        self.enterContext(patch.object(config, 'CAMERA_BACKEND', 'synthetic'))
        self.enterContext(patch.object(RecognitionEngine, 'ensure_model_available'))
        self.enterContext(patch.object(RecognitionEngine, 'detect_and_extract', return_value=[]))
        self.enterContext(patch.object(Meals, 'meal_at', return_value='lunch'))
        self.addCleanup(web.shutdown_pipeline)
        self.client = web.app.test_client()
        sign_in(self.client, self.db, 'staff')

    def switch(self, on):
        return self.client.post('/api/staff/camera', json=dict(on=on))

    def test_off_releases_the_camera_and_on_brings_it_back(self):
        self.assertTrue(self.client.get('/api/door').get_json()['camera'])
        backend = web.camera_manager.backend
        self.assertEqual(self.switch(False).status_code, 200)
        self.assertFalse(backend.running)
        self.assertFalse([t for t in threading.enumerate() if t.name == 'CameraAcquisitionThread'])
        for _ in range(3):  # Pages that keep asking must not turn it on again.
            state = self.client.get('/api/door').get_json()
            self.assertEqual((state['camera'], state['camera_off'], state['show']['title']), (False, True, 'Camera is off'))
        self.assertEqual(self.client.get('/stream.mjpg').status_code, 503)
        person = self.db.people.add('Asha', 'A1')
        self.assertEqual(self.client.post('/api/staff/approve', json=dict(person_id=person)).get_json()['code'], 'meal')
        self.assertEqual(self.switch(True).status_code, 200)
        self.assertTrue(self.client.get('/api/door').get_json()['camera'])

    def test_a_camera_that_cannot_open_is_reported(self):
        self.switch(False)
        with patch.object(web, 'CameraManager', side_effect=RuntimeError('Cannot open camera index 0')):
            answer = self.switch(True)
        self.assertEqual(answer.status_code, 503)
        self.assertIn('Cannot open camera', answer.get_json()['message'])

    def test_the_door_screen_cannot_switch_it(self):
        sign_in(self.client, self.db)
        self.client.post('/api/accounts/door-screen')
        self.assertEqual(self.switch(False).status_code, 403)
        self.assertFalse(web.camera_off)

    def test_bad_request(self):
        self.assertEqual(self.client.post('/api/staff/camera', json=dict(on='no')).status_code, 400)


if __name__ == '__main__':
    unittest.main()
