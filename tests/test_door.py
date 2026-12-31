"""Frames become single arrivals, and the door, PIN and staff share one decision."""
import importlib
import sqlite3
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src import auth, config
from src.access import DecisionCoordinator
from src.meals import Meals
from src.people import PersonError
from src.recognition_engine import AnnotationOverlay, FaceBox, RecognitionEngine, RecognizedFace
from helpers import add_person, memory_db, sign_in

web = importlib.import_module('src.app')
FRAME = np.full((400, 400, 3), 90, dtype=np.uint8)


class DoorTests(unittest.TestCase):
    def setUp(self):
        self.db = memory_db(self)
        self.vectors = np.eye(512)
        self.ids = {name: add_person(self.db, name, self.vectors[i], f'{name[0]}1') for i, name in enumerate(('Asha', 'Bala'))}
        self.action = Mock(return_value=None)
        self.door = DecisionCoordinator(self.db, self.action, verify=RecognitionEngine(self.db).verify)
        self.meal = self.enterContext(patch.object(Meals, 'meal_at', return_value='lunch'))
        self.now = 100.0
        self.enterContext(patch('src.access.time.monotonic', side_effect=lambda: self.now))
        self.number = 0

    def face(self, name=None, size=100, left=0):
        person = self.ids.get(name)
        vector = self.vectors[list(self.ids).index(name)] if person else self.vectors[50]
        return RecognizedFace(FaceBox(0, left + size, size, left), vector, name or 'Unknown', .9, .01, person is not None, person)

    def see(self, *faces, seconds=.3):
        self.now += seconds
        self.number += 1
        self.door.apply_frame(list(faces), self.number, 's', FRAME)
        return faces

    def codes(self):
        return [event.code for event in self.door.events]

    def attempts(self):
        return [item['reason'] for item in self.db.meals.attempts()]

    def test_standing_there_is_one_visit_with_one_door_action(self):
        for _ in range(100):
            face, = self.see(self.face('Asha'))
            self.assertEqual((face.decision, face.action_outcome), ('allow', 'succeeded'))
        self.assertEqual(self.codes(), ['meal'])
        self.assertEqual(self.action.call_count, 1)
        self.assertEqual(self.action.call_args.args[0].name, 'Asha')
        self.assertEqual(len(self.db.get_recent_logs()), 1)

    def test_coming_back_counts_after_three_seconds_away(self):
        self.see(self.face('Asha'))
        self.see(seconds=2.5)
        self.see(self.face('Asha'), seconds=.4)
        self.assertEqual(self.codes(), ['meal'])
        self.see(seconds=1)
        self.see(self.face('Asha'), seconds=2.5)
        self.assertEqual(self.codes(), ['meal', 'repeat'])
        self.assertEqual(self.db.meals.today()['counts']['lunch'], 1)

    def test_only_the_nearest_person_is_checked(self):
        near, far = self.see(self.face('Asha', 200), self.face('Bala', 100, 220))
        self.assertEqual((near.decision, far.decision), ('allow', 'observe'))
        self.see(self.face('Bala', 200))  # Bala was visible all along, and is now first in the queue.
        self.assertEqual([event.name for event in self.door.events], ['Asha', 'Bala'])

    def test_two_people_at_the_same_distance_must_separate(self):
        for _ in range(20):
            faces = self.see(self.face('Asha', 200), self.face(None, 190, 205))
            self.assertTrue(all(face.reason == 'one_at_a_time' for face in faces))
        self.assertEqual((self.codes(), self.attempts()), ([], []))
        self.assertEqual(self.door.snapshot()['hint'], 'crowded')

    def test_unknown_person_gives_one_attempt_with_a_photo(self):
        for _ in range(9):
            face, = self.see(self.face())
            self.assertEqual(face.decision, 'observe', 'still being checked')
        self.assertEqual(self.attempts(), [])
        for _ in range(60):
            face, = self.see(self.face())
        self.assertEqual((face.decision, face.name), ('deny', 'Unknown'))
        self.assertEqual(self.attempts(), ['not_recognised'])
        self.assertEqual(self.db.meals.picture('attempts', 'id', 1)[:2], b'\xff\xd8')
        self.see(seconds=4)
        for _ in range(12):
            self.see(self.face())
        self.assertEqual(len(self.attempts()), 2)
        self.action.assert_not_called()

    def test_brief_misses_do_not_make_an_attempt(self):
        for _ in range(20):
            self.see(self.face())
            self.see(self.face('Asha'))
        self.assertEqual((self.codes(), self.attempts()), (['meal'], []))

    def test_enrolling_does_not_count_as_eating(self):
        self.door.enrolling()
        for _ in range(15):
            face, = self.see(self.face('Asha'))
            self.assertEqual(face.decision, 'observe')
        self.see(self.face())
        self.assertEqual(self.door.snapshot()['hint'], 'enrolling')
        self.assertEqual(self.door.admit(self.ids['Bala'], 'pin').code, 'meal')
        for _ in range(20):  # The pause is over, but they are still standing there.
            self.see(self.face('Asha'))
        self.assertEqual((self.codes(), self.attempts()), (['meal'], []))
        self.see(seconds=4)
        self.see(self.face('Asha'))
        self.assertEqual([event.name for event in self.door.events], ['Bala', 'Asha'])

    def test_old_frames_are_ignored(self):
        self.door.apply_frame([], 5, 's')
        self.assertIsNone(self.door.apply_frame([self.face('Asha')], 5, 's'))
        self.assertIsNone(self.door.apply_frame([self.face('Asha')], 4, 's'))
        self.assertEqual(self.codes(), [])

    def test_failed_and_missing_door_are_reported_honestly(self):
        self.action.side_effect = OSError('relay disconnected')
        self.assertEqual(self.door.admit(self.ids['Asha'], 'pin').action_outcome, 'failed')
        self.assertIn('relay disconnected', self.db.get_recent_logs()[0]['action_detail'])
        self.door.action = None
        self.assertEqual(self.door.admit(self.ids['Bala'], 'pin').action_outcome, 'not_configured')
        self.assertTrue(self.door.snapshot()['simulated_door'])

    def test_door_stays_closed_when_nothing_can_be_saved(self):
        with patch.object(self.db, 'log_recognition', side_effect=sqlite3.OperationalError('disk full')), self.assertLogs('src.access', 'ERROR'):
            event = self.door.admit(self.ids['Asha'], 'pin')
        self.assertEqual((event.code, event.opens, event.message), ('fault', False, 'Please see staff'))
        self.action.assert_not_called()
        self.assertEqual(self.door.admit(self.ids['Asha'], 'pin').code, 'meal')

    def test_simulated_camera_and_faults_admit_nobody_by_face(self):
        self.door.enabled = False
        face, = self.see(self.face('Asha'))
        self.assertEqual((face.decision, face.reason), ('deny', 'simulation'))
        self.door.enabled = True
        self.door.fault(1, 's', 'encoder failed')
        face, = self.see(self.face('Bala'))
        self.assertEqual((face.decision, face.reason), ('deny', 'fault'))
        self.action.assert_not_called()
        self.assertEqual(self.door.admit(self.ids['Bala'], 'pin').code, 'meal')

    def test_pin_user_in_front_of_the_camera_is_not_a_second_visit(self):
        self.door.admit(self.ids['Asha'], 'pin')
        self.see(self.face('Asha'))
        self.assertEqual(self.codes(), ['meal'])

    def test_closed_mess_checks_nobody_and_opens_for_whoever_waits(self):
        self.meal.return_value = None
        for _ in range(20):
            face, = self.see(self.face('Asha'))
            self.assertEqual((face.decision, face.reason), ('observe', 'mess_closed'))
            self.see(self.face())
        with self.assertRaisesRegex(PersonError, 'closed'):
            self.door.admit(self.ids['Asha'], 'staff', 'helper')
        self.assertEqual((self.codes(), self.attempts(), self.db.get_recent_logs()), ([], [], []))
        self.assertEqual(self.door.snapshot()['hint'], 'mess_closed')
        self.action.assert_not_called()
        self.meal.return_value = 'lunch'
        self.see(self.face('Asha'))
        self.assertEqual(self.codes(), ['meal'])

    def test_snacks_let_everyone_in_once_per_arrival(self):
        self.meal.return_value = 'snacks'
        for mode in ('face', 'roll_face'):
            with self.subTest(mode=mode):
                self.db.meals.set_mode(mode)
                self.door.events.clear()
                self.action.reset_mock()
                self.see(seconds=5)
                for _ in range(40):
                    face, = self.see(self.face())
                self.assertEqual((face.decision, face.name), ('allow', 'Welcome'))
                self.assertEqual((self.codes(), self.action.call_count, self.attempts()), (['snacks'], 1, []))
        self.see(seconds=5)
        self.db.meals.set_mode('face')
        self.see(self.face('Asha'))
        self.assertEqual(self.door.events[-1].name, 'Asha')
        self.assertEqual(self.db.meals.today()['snacks'], 3)

    def test_simulated_camera_admits_nobody_to_snacks(self):
        self.meal.return_value, self.door.enabled = 'snacks', False
        for _ in range(15):
            self.see(self.face())
        self.action.assert_not_called()

    def test_guest_coupon_opens_once_and_counts_nobody_else(self):
        self.see(self.face())
        event = self.door.admit_guest('helper')
        self.assertEqual((event.code, event.opens, event.message), ('guest', True, 'Guest lunch counted'))
        self.assertEqual((self.action.call_count, self.action.call_args.args[0].person_id), (1, None))
        for _ in range(20):
            self.see(self.face())
        self.assertEqual((self.codes(), self.attempts()), (['guest'], []))
        today = self.db.meals.today()
        self.assertEqual((today['guests'], today['counts']['lunch']), (1, 0))
        self.meal.return_value = None
        with self.assertRaisesRegex(PersonError, 'closed'):
            self.door.admit_guest('helper')
        self.assertEqual((self.action.call_count, self.db.meals.today()['guests']), (1, 1))

    def test_guest_is_not_let_in_when_nothing_can_be_saved(self):
        with patch.object(self.db, 'log_recognition', side_effect=OSError('disk full')), self.assertLogs('src.access', 'ERROR'):
            self.assertEqual(self.door.admit_guest('helper').code, 'fault')
        self.action.assert_not_called()
        self.assertEqual(self.db.meals.today()['guests'], 0)

    def test_roll_number_plus_face_compares_with_one_person(self):
        self.db.meals.set_mode('roll_face')
        self.see(self.face('Asha'))
        self.assertEqual((self.codes(), self.door.snapshot()['hint']), ([], 'type_roll'))
        self.door.expect(self.ids['Bala'])
        for _ in range(14):
            face, = self.see(self.face('Asha'))
            self.assertEqual(face.name, 'Unknown')
        self.assertEqual(self.attempts(), ['face_mismatch'])
        self.door.expect(self.ids['Asha'])
        self.see(self.face('Asha'))
        self.assertEqual(self.codes()[-1], 'meal')
        self.door.expect(self.ids['Bala'])
        self.see(self.face('Bala'), seconds=config.EXPECT_SECONDS + 1)
        self.assertEqual(self.codes().count('meal'), 1)

    def test_overlay_marks_only_the_nearest(self):
        faces = self.see(self.face('Asha', 200), self.face('Bala', 100, 220))
        overlay = AnnotationOverlay()
        overlay.update(list(faces))
        with patch('src.recognition_engine.cv2.rectangle') as rectangle, patch('src.recognition_engine.cv2.putText') as text:
            overlay.render(FRAME)
        self.assertEqual([call.args[3] for call in rectangle.call_args_list], [config.COLOR_KNOWN_FACE] * 2 + [config.COLOR_OTHER_FACE])
        self.assertEqual(text.call_args_list[0].args[1], 'Asha: ALLOWED')


class DoorPageTests(unittest.TestCase):
    def setUp(self):
        self.db = memory_db(self)
        self.asha = add_person(self.db, 'Asha', np.eye(512)[0], 'A1')
        self.db.people.set_pin(self.asha, '4826')
        for name, value in (('coordinator', None), ('recognition_engine', None), ('camera_manager', None)):
            self.enterContext(patch.object(web, name, value))
        self.enterContext(patch.object(web, 'get_db_manager', return_value=self.db))
        self.enterContext(patch.object(web, 'camera_ready', return_value=False))
        self.enterContext(patch.object(auth, 'door_limiter', auth.LoginLimiter()))
        self.meal = self.enterContext(patch.object(Meals, 'meal_at', return_value='lunch'))
        self.staff, self.door = web.app.test_client(), web.app.test_client()
        sign_in(self.staff, self.db, 'staff', 'helper')
        sign_in(self.door, self.db)
        self.assertEqual(self.door.post('/api/accounts/door-screen').status_code, 200)

    def pin(self, pin='4826', roll='a1'):
        return self.door.post('/api/door/pin', json=dict(roll_number=roll, pin=pin))

    def test_door_screen_can_do_almost_nothing(self):
        self.assertEqual(self.door.get('/door').status_code, 200)
        self.assertEqual(self.door.get('/').headers['Location'], '/door')
        for url in ('/staff', '/people', '/settings', '/api/staff', '/api/people', '/api/logs', '/api/csv', f'/api/people/{self.asha}/photo', '/account'):
            with self.subTest(url=url):
                self.assertEqual(self.door.get(url).status_code, 403)
        self.assertEqual(self.door.post('/api/staff/approve', json=dict(person_id=self.asha)).status_code, 403)

    def test_pin_works_without_a_camera(self):
        self.assertEqual(self.door.get('/api/door').get_json()['show']['code'], 'no_camera')
        self.assertEqual(self.pin().get_json()['code'], 'meal')
        shown = self.door.get('/api/door').get_json()['show']
        self.assertEqual((shown['title'], shown['message'], shown['tone']), ('Asha', 'Lunch counted', 'good'))
        self.assertNotIn('A1', self.door.get('/api/door').get_data(as_text=True))

    def test_unsaved_check_in_sends_people_to_staff(self):
        with patch.object(self.db, 'log_recognition', side_effect=OSError('disk full')), self.assertLogs('src.access', 'ERROR'):
            self.assertEqual(self.pin().get_json()['code'], 'fault')
        shown = self.door.get('/api/door').get_json()['show']
        self.assertEqual((shown['title'], shown['tone']), ('Please see staff', 'bad'))

    def test_wrong_pins_lock_and_trying_many_people_is_slowed(self):
        for _ in range(config.PIN_MAX_FAILURES):
            self.assertEqual(self.pin('0001').status_code, 422)
        self.assertIn(self.pin().status_code, (400, 429))
        for number in range(30):
            status = self.pin('0001', f'X{number}').status_code
        self.assertEqual(status, 429)
        self.assertEqual(self.db.meals.today()['counts']['lunch'], 0)

    def test_staff_page_flow(self):
        self.meal.return_value = None
        for answer in (self.pin(), self.pin('0001'), self.staff.post('/api/staff/approve', json=dict(person_id=self.asha))):
            self.assertEqual(answer.status_code, 400)
            self.assertIn('The mess is closed', answer.get_json()['message'])
        self.assertEqual(self.door.get('/api/door').get_json()['show']['code'], 'mess_closed')
        self.assertEqual(self.door.post('/api/door/help', json={}).status_code, 200)
        state = self.staff.get('/api/staff').get_json()
        self.assertTrue(state['help'])
        self.staff.post('/api/staff/dismiss', json={})
        self.meal.return_value = 'lunch'
        self.assertEqual(self.staff.post('/api/staff/approve', json=dict(person_id=self.asha)).get_json()['code'], 'meal')
        state = self.staff.get('/api/staff').get_json()
        self.assertEqual((state['help'], state['today']['counts']['lunch']), (False, 1))
        self.assertEqual(self.staff.post(f"/api/meals/{state['latest']['record_id']}/not-this-person").status_code, 200)
        self.assertEqual(self.staff.get('/api/staff').get_json()['today']['counts']['lunch'], 0)
        with self.db.pool.get_connection() as conn:
            self.assertEqual({row[0] for row in conn.execute('SELECT username FROM meal_records')}, {'helper'})

    def test_only_staff_can_accept_a_guest(self):
        self.assertEqual(self.door.post('/api/staff/guest', json={}).status_code, 403)
        self.assertTrue(self.staff.post('/api/staff/guest', json={}).get_json()['opens'])
        state = self.staff.get('/api/staff').get_json()
        self.assertEqual((state['latest']['name'], state['latest']['record_id'], state['today']['guests']), ('Guest', None, 1))
        self.assertEqual(self.door.get('/api/door').get_json()['show']['tone'], 'good')

    def test_roll_numbers_cannot_be_probed(self):
        self.assertEqual(self.door.post('/api/door/roll', json=dict(roll_number='A1')).status_code, 400)
        self.db.meals.set_mode('roll_face')
        self.assertEqual(self.door.post('/api/door/roll', json=dict(roll_number='A1')).status_code, 200)
        self.db.people.add('No Face', 'N1')
        answers = {self.door.post('/api/door/roll', json=dict(roll_number=roll)).get_json()['message'] for roll in ('N1', 'ZZZ')}
        self.assertEqual(len(answers), 1)

    def test_bad_requests(self):
        for url, json in (('/api/staff/approve', {}), ('/api/staff/approve', dict(person_id='1')), ('/api/staff/approve', dict(person_id=None))):
            self.assertEqual(self.staff.post(url, json=json).status_code, 400)
        self.assertEqual(self.staff.post('/api/staff/approve', json=dict(person_id=99)).status_code, 404)
        for json in (dict(), dict(roll_number=5, pin=5), dict(roll_number='A1')):
            self.assertEqual(self.door.post('/api/door/pin', json=json).status_code, 422)


if __name__ == '__main__':
    unittest.main()
