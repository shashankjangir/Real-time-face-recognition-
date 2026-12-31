"""The door: turns arrivals, PINs and staff approvals into one decision, one record and one door action."""
import itertools
import logging
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime

from . import config
from .meals import SNACKS
from .people import PersonError
from .visits import Arrivals, face_photo

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Arrival:
    """What the door action receives."""
    person_id: int  # None for a guest
    name: str
    method: str  # 'face', 'pin' or 'staff'


@dataclass
class Event:
    """One result, as shown on the door and staff screens."""
    id: int
    code: str
    message: str
    opens: bool = False
    person_id: int = None
    name: str = None
    method: str = None
    record_id: int = None
    action_outcome: str = 'not_requested'
    photo: bytes = None
    time: float = 0.0
    at: str = ''


class DecisionCoordinator:
    def __init__(self, db, action=None, enabled=True, verify=None):
        self.db = db
        self.action = action  # Callable(Arrival); raises on failure. None never claims a door opened.
        self.enabled = enabled  # False for the simulated camera, which must never admit anyone.
        self.verify = verify  # Callable(face, person_id): is this face that person?
        self.lock = threading.RLock()
        self.failure = None
        self.session_id = str(uuid.uuid4())
        self.key = uuid.uuid4().hex
        self.numbers = itertools.count(1)
        self.arrivals = Arrivals()
        self.last_frame = {}
        self.hint = 'empty'
        self.hint_at = 0.0
        self.events = deque(maxlen=20)
        self.help_since = None
        self.enrolling_until = 0.0
        self.expected = None  # (person ID, until) in roll number plus face mode

    # -- camera ------------------------------------------------------------
    def apply_frame(self, faces, frame_id, session_id, frame=None):
        """Handle one processed frame. Returns None for old frames."""
        with self.lock:
            if frame_id <= self.last_frame.get(session_id, -1):
                return None
            self.last_frame = {session_id: frame_id}
            self.session_id = session_id
            now = time.monotonic()
            for face in faces:
                face.decision, face.reason, face.action_outcome = 'observe', 'not_nearest', 'not_requested'
            if now < self.enrolling_until:
                self.hint, self.hint_at = 'enrolling', now
                self.arrivals.ignore([face.identity_id for face in faces if face.is_match], bool(faces), now)
                return faces
            serving = self.db.meals.serving()
            if serving is None:
                # Closed: nobody is checked or recorded. Whoever is waiting counts when the meal starts.
                self.hint, self.hint_at, self.expected, self.arrivals = 'mess_closed', now, None, Arrivals()
                for face in faces:
                    face.reason = 'mess_closed'
                return faces
            mode = self.db.meals.mode()
            if self.expected and self.expected[1] < now:
                self.expected = None
            expected = self.expected[0] if self.expected else None
            snacks = serving == SNACKS
            if snacks:
                mode, expected = ('anyone' if mode == 'roll_face' else mode), None  # Nobody types a roll number for free snacks.
            if mode == 'roll_face' and expected is None:
                self.hint, self.hint_at = ('type_roll' if faces else 'empty'), now
                return faces
            if mode == 'roll_face':
                state, face, person = self.arrivals.update(
                    faces, now, lambda face: expected if self.verify and self.verify(face, expected) else None)
            else:
                state, face, person = self.arrivals.update(
                    faces, now, lambda face: face.identity_id if face.is_match and mode != 'anyone' else None)
            self.hint, self.hint_at = state, now
            if state == 'crowded':
                for face in faces:
                    face.reason = 'one_at_a_time'
            elif face is not None:
                if state == 'arrival':
                    self._face_arrival(face, person, frame)
                elif state == 'unknown':
                    self._visitor(face, frame) if snacks else self._unknown(face, expected, frame)
                if state == 'looking':
                    face.reason, face.name = 'looking', 'Unknown'
                else:
                    self._label(face, person)
                    if snacks and person is None and self.enabled and not self.failure:
                        face.decision, face.reason, face.name = 'allow', SNACKS, 'Welcome'
            return faces

    def _face_arrival(self, face, person_id, frame):
        photo = face_photo(frame, face.box, config.EVENT_PHOTO_SIZE) if frame is not None else None
        self.expected = None
        if self.failure or not self.enabled:
            code = 'fault' if self.failure else 'simulation'
            self._log(face.name, code, person_id)
            self._show(code, 'Please see staff' if self.failure else 'Simulated camera: nobody is admitted',
                       person_id=person_id, name=face.name, method='face', photo=photo)
            return
        try:
            self.admit(person_id, 'face', photo=photo, confidence=face.confidence, distance=face.match_distance)
        except PersonError:
            # Deleted while this frame was being matched.
            face.is_match, face.identity_id, face.name = False, None, 'Unknown'

    def _visitor(self, face, frame):
        """Someone who is not enrolled came for snacks, which are open to everyone."""
        if self.failure or not self.enabled:
            self._unknown(face, None, frame)
            return
        try:
            result = self.db.meals.snack_visitor(session_id=self.session_id, event_key=f'{self.key}:{next(self.numbers)}',
                                                 action_outcome='not_configured' if self.action is None else 'pending')
        except PersonError:
            return  # Snacks ended this very moment.
        except Exception:
            logger.exception('The snack visit could not be saved')
            self._show('fault', 'Please see staff', method='face')
            return
        self._show(SNACKS, result.message, opens=True, name='Welcome', method='face',
                   action_outcome=self._open_door(result, Arrival(None, 'Welcome', 'face')))

    def _unknown(self, face, expected, frame):
        photo = face_photo(frame, face.box, config.EVENT_PHOTO_SIZE) if frame is not None else None
        reason = 'face_mismatch' if expected else 'not_recognised'
        if self.enabled and not self.failure:
            try:
                self.db.meals.save_attempt(reason, photo, expected)
            except Exception:
                logger.exception('The failed attempt could not be saved')
        self._log('Unknown', reason, None, confidence=0, distance=face.match_distance)
        self._show(reason, 'Not recognised. Use your PIN or call staff.', method='face', photo=photo)

    def _label(self, face, person_id):
        """Give the video overlay the result that is on the door screen for this person."""
        event = next((event for event in reversed(self.events) if event.person_id == person_id), None) if person_id else None
        if event:
            face.decision, face.reason, face.action_outcome = 'allow' if event.opens else 'deny', event.code, event.action_outcome
        else:
            face.decision, face.reason, face.name = 'deny', 'not_recognised', 'Unknown'

    # -- decisions ---------------------------------------------------------
    def admit(self, person_id, method, username=None, photo=None, confidence=1.0, distance=0.0):
        """Apply the meal rules to one person, record the result, then open the door if allowed."""
        with self.lock:
            outcome = 'not_configured' if self.action is None else 'pending'
            try:
                # Everything is saved before the door moves. If saving fails, it stays closed.
                result = self.db.meals.check_in(person_id, method, username=username, photo=photo,
                                                session_id=self.session_id, event_key=f'{self.key}:{next(self.numbers)}',
                                                action_outcome=outcome, confidence=confidence, distance=distance)
            except PersonError:
                raise
            except Exception:
                logger.exception('The check-in could not be saved')
                return self._show('fault', 'Please see staff', person_id=person_id, method=method, photo=photo)
            # Standing in front of the camera after using a PIN is not a second arrival.
            self.arrivals.handled.add(person_id)
            self.arrivals.last_seen[person_id] = time.monotonic()
            if not result.opens:
                outcome = 'not_requested'
            else:
                outcome = self._open_door(result, Arrival(person_id, result.name, method))
            return self._show(result.code, result.message, opens=result.opens, person_id=person_id, name=result.name,
                              method=method, record_id=result.record_id, action_outcome=outcome, photo=photo)

    def admit_guest(self, username, photo=None):
        """Staff took a paper coupon from someone who is not enrolled."""
        with self.lock:
            try:
                result = self.db.meals.guest(username, session_id=self.session_id, event_key=f'{self.key}:{next(self.numbers)}',
                                             action_outcome='not_configured' if self.action is None else 'pending')
            except PersonError:
                raise
            except Exception:
                logger.exception('The guest meal could not be saved')
                return self._show('fault', 'Please see staff', method='staff', photo=photo)
            # The camera does not know the guest, who is still standing there.
            self.arrivals.ignore([], True, time.monotonic())
            return self._show('guest', result.message, opens=True, name='Guest', method='staff', photo=photo,
                              action_outcome=self._open_door(result, Arrival(None, 'Guest', 'staff')))

    def _open_door(self, result, arrival):
        """Move the door, if there is one, and record what happened."""
        if self.action is None:
            return 'not_configured'
        outcome, detail = 'succeeded', arrival.method
        try:
            if self.action(arrival) is False:
                raise RuntimeError('Actuator reported failure')
        except Exception as exc:
            outcome, detail = 'failed', f'{arrival.method}: {exc}'
        self.db.update_action_outcome(result.log_id, outcome, detail)
        return outcome

    def expect(self, person_id):
        """Roll number plus face: compare the next face with this person only."""
        with self.lock:
            self.expected = (person_id, time.monotonic() + config.EXPECT_SECONDS)
            self.arrivals = Arrivals()

    def enrolling(self):
        """Someone is in front of the camera to be enrolled, not to eat. PINs and staff approval still work."""
        with self.lock:
            self.enrolling_until = time.monotonic() + config.ENROLLING_SECONDS

    def call_staff(self):
        with self.lock:
            self.help_since = time.monotonic()

    def staff_came(self):
        with self.lock:
            self.help_since = None

    def clear(self):
        """Forget everyone, after all people were deleted."""
        with self.lock:
            self.events.clear()
            self.arrivals, self.expected = Arrivals(), None

    def _show(self, code, message, **details):
        event = Event(next(self.numbers), code, message, time=time.monotonic(), at=f'{datetime.now():%H:%M}', **details)
        self.events.append(event)
        return event

    # -- faults ------------------------------------------------------------
    def fault(self, frame_id, session_id, detail):
        """Stop admitting by face until the service restarts. PIN and staff approval keep working."""
        with self.lock:
            self.failure = detail
            self._log('System', 'pipeline_failure', None, detail=detail, confidence=0, session_id=session_id, frame_id=frame_id)

    def outage(self, session_id, detail):
        """Record a temporary camera loss. No frames arrive during it, so nobody can be allowed."""
        with self.lock:
            self._log('System', 'camera_unavailable', None, detail=detail, confidence=0, session_id=session_id)

    def _log(self, name, reason, person_id, detail=None, confidence=1.0, distance=0.0, session_id=None, frame_id=None):
        try:
            self.db.log_recognition(person_id, name, confidence, distance, 'rejected', frame_id, session_id or self.session_id,
                                    config.FACE_MODEL, decision='deny', reason=reason,
                                    action_outcome='not_requested', action_detail=detail, event_key=f'{self.key}:{next(self.numbers)}')
        except Exception:
            logger.exception('Could not save the access history entry "%s"', reason)

    # -- screens -----------------------------------------------------------
    def snapshot(self):
        """Current state for the door and staff screens."""
        with self.lock:
            now = time.monotonic()
            if self.help_since and now - self.help_since > config.WAITING_SECONDS:
                self.help_since = None
            latest = self.events[-1] if self.events else None
            return dict(event=latest if latest and now - latest.time <= config.RESULT_SECONDS else None, latest=latest,
                        hint=self.hint if now - self.hint_at <= 1.0 else 'empty',
                        help=self.help_since is not None, simulated_door=self.action is None)

    def event_photo(self, number):
        with self.lock:
            return next((event.photo for event in self.events if event.id == number), None)
