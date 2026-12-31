"""Managing people, their faces and PINs. Finding people is open to staff; changes need an admin."""
import base64
import secrets
import threading
import time

import cv2
import numpy as np
from flask import Blueprint, Response, g, jsonify, render_template, request

from .. import app as station
from .. import auth, config, people_import
from ..camera import SyntheticBackend
from ..enroll import capture_face
from ..people import PersonError
from ..recognition_engine import RecognitionEngine

routes = Blueprint('people', __name__)
PAGE_SIZE = 50


class PendingFaces:
    """Faces waiting for "save anyway", so what is saved is exactly what was questioned."""
    def __init__(self):
        self.lock = threading.Lock()
        self.items = {}

    def _expire(self):
        self.items = {key: item for key, item in self.items.items() if item[0] > time.monotonic()}

    def keep(self, *owner_and_face):
        with self.lock:
            self._expire()
            while len(self.items) >= 20:
                self.items.pop(next(iter(self.items)))
            token = secrets.token_urlsafe(16)
            self.items[token] = (time.monotonic() + 120, *owner_and_face)
            return token

    def take(self, token, user_id, person_id):
        with self.lock:
            self._expire()
            item = self.items.get(token) if isinstance(token, str) else None
            if item is None or item[1:3] != (user_id, person_id):
                raise PersonError('That capture has expired. Please capture again.')
            del self.items[token]
            return item[3]


pending = PendingFaces()


@routes.errorhandler(PersonError)
def refused(exc):
    return jsonify(status='error', message=str(exc)), 400


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise PersonError('A JSON object is required.')
    return data


def people():
    return station.get_db_manager().people


def label(person):
    return person['roll_number'] or f"person {person['id']}"


def missing():
    return jsonify(status='error', message='This person no longer exists.'), 404


def refresh_recognition():
    if station.recognition_engine:
        station.recognition_engine.reload_identities()


def decisions_paused():
    """Hold decisions during a removal, so none can refer to someone who is half removed."""
    return station.get_coordinator().lock


@routes.get('/people')
def page():
    return render_template('people.html', quality_threshold=config.ENROLLMENT_MIN_QUALITY,
                           maximum=config.MAX_FACES_PER_PERSON, recommended=config.RECOMMENDED_FACES)


@routes.get('/api/people')
def search():
    offset = request.args.get('offset', default=0, type=int)
    if not 0 <= offset <= 1_000_000:
        raise PersonError('Offset is out of range.')
    rows, total = people().search(request.args.get('q', '')[:120], request.args.get('show', 'all'), PAGE_SIZE, offset)
    return jsonify(status='success', people=rows, total=total, offset=offset)


@routes.post('/api/people')
def add():
    data = body()
    person_id = people().add(data.get('name'), data.get('roll_number'))
    person = people().get(person_id)
    auth.record('added person', label(person))
    return jsonify(status='success', person=person), 201


@routes.get('/api/people/<int:person_id>')
def details(person_id):
    person = people().get(person_id)
    return jsonify(status='success', person=person) if person else missing()


@routes.get('/api/people/<int:person_id>/photo')
def photo(person_id):
    jpeg = people().photo(person_id)
    return Response(jpeg, mimetype='image/jpeg') if jpeg else missing()


@routes.patch('/api/people/<int:person_id>')
def change(person_id):
    data = body()
    if not people().update(person_id, data.get('name'), data.get('roll_number')):
        return missing()
    refresh_recognition()
    person = people().get(person_id)
    auth.record('changed person', label(person))
    return jsonify(status='success', person=person)


@routes.post('/api/people/<int:person_id>/close')
def close(person_id):
    person = people().get(person_id)
    if person is None:
        return missing()
    with decisions_paused():
        closed = people().close(person_id)
    if not closed:
        raise PersonError('This account is already closed.')
    refresh_recognition()
    auth.record('closed account of', label(person))
    return jsonify(status='success', person=people().get(person_id))


@routes.post('/api/people/<int:person_id>/reopen')
def reopen(person_id):
    if not people().reopen(person_id):
        raise PersonError('This account is not closed.')
    person = people().get(person_id)
    auth.record('reopened account of', label(person))
    return jsonify(status='success', person=person)


@routes.delete('/api/people/<int:person_id>')
def delete(person_id):
    person = people().get(person_id)
    with decisions_paused():
        deleted = people().delete(person_id)
    if not deleted:
        return missing()
    refresh_recognition()
    auth.record('deleted person', label(person))
    return jsonify(status='success', message='Person and face data deleted.')


def read_upload(upload):
    data = np.frombuffer(upload.read(), dtype=np.uint8)
    try:
        image = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    except cv2.error:
        image = None
    if image is None:
        raise ValueError('This photo could not be read. Use a JPG or PNG of up to 40 megapixels.')
    scale = 1600 / max(image.shape[:2])
    return cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else image


@routes.post('/api/people/<int:person_id>/faces')
def add_face(person_id):
    person = people().get(person_id)
    if person is None:
        return missing()
    if person['status'] != 'active':
        raise PersonError('This account is closed. Reopen it first.')
    if person['faces'] >= config.MAX_FACES_PER_PERSON:
        raise PersonError(f"This person already has {person['faces']} faces. Remove them first to start again.")
    upload = request.files.get('photo')
    data = {} if upload else body()
    if data.get('confirm'):
        face = pending.take(data['confirm'], g.user['id'], person_id)
    else:
        try:
            if upload:
                frame, source = read_upload(upload), 'photo'
                # A photo can be added while the camera is unavailable.
                engine = station.recognition_engine or RecognitionEngine(station.get_db_manager())
            else:
                station.initialize_pipeline()
                station.get_coordinator().enrolling()
                if isinstance(station.camera_manager.backend, SyntheticBackend):
                    return jsonify(status='error', message='Enrollment requires a real camera.'), 503
                frame, source, engine = station.camera_manager.get_frame(), 'camera', station.recognition_engine
            encoding, quality, jpeg = capture_face(frame, engine)
        except ValueError as exc:
            return jsonify(status='error', message=str(exc)), 422
        face = dict(encoding=encoding, quality=quality, source=source, photo=jpeg)
        warnings = people().face_warnings(person_id, encoding)
        if warnings:
            similar = people().get(warnings[-1][1])  # Someone else matters more than the person's own photo.
            return jsonify(status='confirm', message=' '.join(message for message, _ in warnings), similar=similar,
                           capture='data:image/jpeg;base64,' + base64.b64encode(jpeg).decode(),
                           confirm=pending.keep(g.user['id'], person_id, face)), 409
    count = people().add_face(person_id, **face)
    refresh_recognition()
    auth.record('added face for', label(person), f"{face['source']}, quality {face['quality']}" + (', warning accepted' if data.get('confirm') else ''))
    return jsonify(status='success', faces=count, quality=face['quality'], person=people().get(person_id)), 201


@routes.delete('/api/people/<int:person_id>/faces')
def remove_faces(person_id):
    person = people().get(person_id)
    if person is None:
        return missing()
    with decisions_paused():
        removed = people().remove_faces(person_id)
    refresh_recognition()
    auth.record('removed faces of', label(person), str(removed))
    return jsonify(status='success', person=people().get(person_id))


@routes.put('/api/people/<int:person_id>/pin')
def set_pin(person_id):
    person = people().get(person_id)
    if person is None:
        return missing()
    if not people().set_pin(person_id, body().get('pin')):
        raise PersonError('This account is closed. Reopen it first.')
    auth.record('set PIN for', label(person))
    return jsonify(status='success', person=people().get(person_id))


@routes.post('/api/people/import')
def import_list():
    upload = request.files.get('list')
    if upload is None or not upload.filename:
        raise PersonError('Choose a .csv or .xlsx file.')
    data, db = upload.read(), station.get_db_manager()
    token = request.form.get('token')
    if not token:
        return jsonify(status='success', **people_import.preview(db, upload.filename, data))
    counts = people_import.save(db, upload.filename, data, token)
    refresh_recognition()
    auth.record('imported people', None, f"{counts['new']} new, {counts['rename']} renamed")
    return jsonify(status='success', counts=counts)
