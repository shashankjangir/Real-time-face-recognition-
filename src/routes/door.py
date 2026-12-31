"""The door touchscreen and the staff page."""
from datetime import datetime

from flask import Blueprint, Response, g, jsonify, render_template, request

from .. import app as station
from .. import auth, config
from ..people import PersonError, PinLocked
from ..visits import face_photo, nearest
from .people import body, label, missing, refused

routes = Blueprint('door', __name__)
routes.register_error_handler(PersonError, refused)

HINTS = {
    'empty': ('Ready', 'Look at the camera'),
    'looking': ('Looking…', 'Move closer and face the camera'),
    'enrolling': ('One moment, please', 'Someone is being enrolled'),
    'mess_closed': ('One moment, please', ''),  # The meal has just started
    'crowded': ('One person at a time, please', 'The others step back a little'),
    'type_roll': ('Type your roll number', 'Then look at the camera'),
    'waiting': ('Ready', 'Next person, please'),
}


def meals():
    return station.get_db_manager().meals


def live_photo():
    """The nearest face right now, to keep with a PIN or staff check-in. None without a camera."""
    try:
        engine, camera = station.recognition_engine, station.camera_manager
        frame = camera.get_frame() if camera and engine else None
        face, _ = nearest(engine.overlay.get_active_faces()) if frame is not None else (None, False)
        return face_photo(frame, face.box, config.EVENT_PHOTO_SIZE) if face else None
    except RuntimeError:
        return None


@routes.get('/door')
def page():
    return render_template('door.html')


@routes.get('/api/door')
def state():
    now, door = datetime.now(), station.get_coordinator().snapshot()
    times, camera = meals().times(), station.camera_ready()
    meal = meals().meal_at(times, now)
    event, mode = door['event'], meals().mode()
    if event:
        title, message = event.name or 'Not recognised', event.message
        if event.code == 'fault':
            title, message = 'Please see staff', 'Your check-in could not be saved'
        shown = dict(id=event.id, code=event.code, title=title, message=message,
                     tone='good' if event.opens else 'bad')
    elif meal is None:
        following = meals().next_meal(times, now)
        shown = dict(id=None, code='mess_closed', title='The mess is closed', message=f'{following.title()} from {times[following][0]}', tone='idle')
    elif not camera:
        shown = dict(id=None, code='no_camera', title='Camera is off' if station.camera_off else 'Camera unavailable', message='Use your PIN or call staff', tone='wait')
    else:
        hint = 'type_roll' if mode == 'roll_face' and door['hint'] in ('empty', 'waiting') and not station.get_coordinator().expected else door['hint']
        title, message = HINTS[hint]
        shown = dict(id=None, code=hint, title=title, message=message, tone='idle')
    following = meals().next_meal(times, now)
    return jsonify(status='success', show=shown, mode=mode, clock=f'{now:%H:%M}', camera=camera, camera_off=station.camera_off,
                   meal=dict(name=meal, start=times[meal][0], end=times[meal][1]) if meal else None,
                   next=dict(name=following, start=times[following][0]), help=door['help'], simulated_door=door['simulated_door'])


@routes.post('/api/door/pin')
def pin():
    data = body()
    if meals().serving() is None:
        raise PersonError(meals().closed_message())
    roll = data.get('roll_number') if isinstance(data.get('roll_number'), str) else ''
    # Slows someone trying one PIN on many roll numbers; each roll number has its own lock too.
    if not auth.door_limiter.allow(roll.strip().upper()[:32], 'door'):
        return jsonify(status='error', message='Too many wrong tries. Please call staff.'), 429
    try:
        person = station.get_db_manager().people.check_pin(roll, data.get('pin'))
    except PinLocked:
        meals().save_attempt('pin_locked', live_photo())
        raise
    if person is None:
        return jsonify(status='error', message='Wrong roll number or PIN.'), 422  # Not 401: the screen itself is signed in
    auth.door_limiter.succeeded(roll.strip().upper()[:32], 'door')
    event = station.get_coordinator().admit(person['id'], 'pin', photo=live_photo())
    return jsonify(status='success', code=event.code)


@routes.post('/api/door/roll')
def roll():
    if meals().mode() != 'roll_face':
        raise PersonError('This station does not use roll numbers with faces.')
    if meals().serving() is None:
        raise PersonError(meals().closed_message())
    person = station.get_db_manager().people.by_roll(body().get('roll_number'))
    if person is None or person['status'] != 'active' or not person['faces']:
        # One answer for all cases, so the door cannot be used to look people up.
        raise PersonError('This roll number cannot be used here. Try your PIN or call staff.')
    station.get_coordinator().expect(person['id'])
    return jsonify(status='success')


@routes.post('/api/door/help')
def call_staff():
    station.get_coordinator().call_staff()
    return jsonify(status='success')


@routes.get('/staff')
def staff_page():
    return render_template('staff.html')


def described(event):
    person = station.get_db_manager().people.get(event.person_id) if event.person_id else None
    record = event.record_id if event.record_id and event.code == 'meal' else None
    return dict(id=event.id, code=event.code, message=event.message, opens=event.opens, method=event.method, at=event.at, record_id=record,
                name=event.name, roll_number=person and person['roll_number'], person_id=person and person['id'],
                has_photo=bool(person and person['has_photo']), has_live=event.photo is not None)


@routes.get('/api/staff')
def staff_state():
    door, now, times = station.get_coordinator().snapshot(), datetime.now(), meals().times()
    meal = meals().meal_at(times, now)
    return jsonify(status='success', latest=described(door['latest']) if door['latest'] else None, help=door['help'],
                   meal=meal, next=dict(name=meals().next_meal(times, now), start=times[meals().next_meal(times, now)][0]), today=meals().today(now), attempts=meals().attempts(), camera=station.camera_ready(), camera_off=station.camera_off,
                   simulated_door=door['simulated_door'], clock_problem=meals().clock_problem(now))


def find(person_id):
    if not isinstance(person_id, int):
        raise PersonError('Choose a person.')
    return station.get_db_manager().people.get(person_id)


@routes.post('/api/staff/approve')
def approve():
    person = find(body().get('person_id'))
    if person is None:
        return missing()
    event = station.get_coordinator().admit(person['id'], 'staff', username=g.user['username'], photo=live_photo())
    auth.record('approved', label(person), event.code)
    return jsonify(status='success', code=event.code, name=event.name, message=event.message, opens=event.opens)


@routes.post('/api/staff/guest')
def guest():
    event = station.get_coordinator().admit_guest(g.user['username'], live_photo())
    auth.record('received a guest coupon', None, event.code)
    return jsonify(status='success', code=event.code, message=event.message, opens=event.opens)


@routes.post('/api/staff/camera')
def camera_switch():
    on = body().get('on')
    if not isinstance(on, bool):
        raise PersonError('Say whether the camera should be on.')
    auth.record('turned the camera on' if on else 'turned the camera off')
    station.switch_camera(on)
    return jsonify(status='success')


@routes.post('/api/staff/dismiss')
def dismiss():
    station.get_coordinator().staff_came()
    return jsonify(status='success')


@routes.post('/api/meals/<int:record_id>/not-this-person')
def not_this_person(record_id):
    person = station.get_db_manager().people.get(meals().not_this_person(record_id, g.user['username']))
    auth.record('cancelled a meal of', label(person), 'Not this person')
    return jsonify(status='success')


def picture(jpeg):
    return Response(jpeg, mimetype='image/jpeg') if jpeg else (jsonify(status='error', message='No photo.'), 404)


@routes.get('/api/staff/events/<int:number>/photo')
def event_picture(number):
    return picture(station.get_coordinator().event_photo(number))


@routes.get('/api/attempts/<int:number>/photo')
def attempt_picture(number):
    return picture(meals().picture('attempts', 'id', number))


@routes.get('/api/meals/<int:number>/photo')
def meal_picture(number):
    return picture(meals().picture('meal_photos', 'record_id', number))
