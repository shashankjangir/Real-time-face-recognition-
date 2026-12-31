"""Admin tools for the mess: rebates, corrections, settings, fees and files."""
import io
import tempfile
from datetime import date

from flask import Blueprint, g, jsonify, render_template, request, send_file

from .. import app as station
from .. import auth, reports
from ..fees import read_month
from ..meals import MEALS, SERVINGS
from ..people import PersonError
from .people import body, label, missing, refresh_recognition, refused

routes = Blueprint('mess', __name__)
routes.register_error_handler(PersonError, refused)
EXCEL = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def database():
    return station.get_db_manager()


@routes.get('/api/people/<int:person_id>/meals')
def person_meals(person_id):
    """One month of a person, for the People page."""
    month = read_month(request.args.get('month') or f'{date.today():%Y-%m}')
    if database().people.get(person_id) is None:
        return missing()
    person = next(reports.load(database(), month, month, person_id), None)
    days = [dict(day=day.isoformat(), rebate=day in person.rebate, notes=person.notes.get(day, []), snacks=person.snacks.get(day),
                 **{meal: person.meals.get((day, meal)) for meal in MEALS}) for day in reversed(person.days)] if person else []
    return jsonify(status='success', today=date.today().isoformat(), days=days, counts=person.counts if person else {}, rebates=database().meals.rebates(person_id))


@routes.post('/api/people/<int:person_id>/corrections')
def correct(person_id):
    person, data = database().people.get(person_id), body()
    if person is None:
        return missing()
    database().meals.correct(person_id, data.get('day'), data.get('meal'), data.get('change'), data.get('reason'), g.user['username'])
    auth.record('corrected a meal of', label(person), f"{data['change']} {data['meal']} {data['day']}")
    return jsonify(status='success')


@routes.post('/api/people/<int:person_id>/rebates')
def add_rebate(person_id):
    person, data = database().people.get(person_id), body()
    if person is None:
        return missing()
    database().meals.add_rebate(person_id, data.get('first_day'), data.get('last_day'), data.get('reason'), g.user['username'])
    auth.record('added a rebate for', label(person), f"{data['first_day']} to {data['last_day']}")
    return jsonify(status='success'), 201


@routes.post('/api/rebates/<int:rebate_id>/end')
def end_rebate(rebate_id):
    person = database().people.get(database().meals.end_rebate(rebate_id, g.user['username']))
    auth.record('ended a rebate of', label(person))
    return jsonify(status='success')


@routes.get('/api/people/<int:person_id>/file')
def person_file(person_id):
    first = read_month(request.args.get('from'))
    last = read_month(request.args.get('to') or request.args.get('from'))
    if database().people.get(person_id) is None:
        return missing()
    person = next(reports.load(database(), first, last, person_id), None)
    if person is None:
        raise PersonError('This person has no days in that period.')
    auth.record('downloaded the meals of', person.label, f'{first:%Y-%m} to {last:%Y-%m}')
    return send_file(io.BytesIO(reports.workbook(person, first, last)), EXCEL, as_attachment=True,
                     download_name=reports.file_name(person, first, last))


def send_zip(make, name):
    output = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
    try:
        make(output)
    except BaseException:
        output.close()
        raise
    output.seek(0)
    return send_file(output, 'application/zip', as_attachment=True, download_name=name)


@routes.get('/api/reports/month')
def month_zip():
    month = read_month(request.args.get('month'))
    auth.record('downloaded all meals', None, f'{month:%Y-%m}')
    return send_zip(lambda output: reports.everyone(database(), month, month, output), f'meals-{month:%Y-%m}.zip')


@routes.get('/settings')
def page():
    return render_template('settings.html', meals=SERVINGS)


@routes.get('/reports')
def reports_page():
    return render_template('reports.html', today=date.today())


@routes.get('/api/settings')
def settings():
    meals, period = database().meals, reports.semester(database())
    return jsonify(status='success', times=meals.times(), mode=meals.mode(), rates=database().fees.rates(),
                   semester=dict(period, first=period['first'] and f"{period['first']:%Y-%m}", last=f"{period['last']:%Y-%m}"),
                   clock_problem=meals.clock_problem())


@routes.put('/api/settings/times')
def set_times():
    database().meals.set_times(body().get('times'))
    auth.record('changed meal times', None, ', '.join(f'{meal} {start}-{end}' for meal, (start, end) in database().meals.times().items()))
    return jsonify(status='success')


@routes.put('/api/settings/mode')
def set_mode():
    database().meals.set_mode(body().get('mode'))
    auth.record('changed station mode', None, database().meals.mode())
    return jsonify(status='success')


@routes.post('/api/settings/rates')
def add_rate():
    data = body()
    database().fees.add_rate(data, g.user['username'])
    auth.record('added fee rates', None, f"from {data['valid_from']}")
    return jsonify(status='success'), 201


@routes.get('/api/semester/export')
def export_semester():
    auth.record('exported the semester')
    return send_zip(lambda output: reports.export_semester(database(), output), f'semester-{date.today():%Y-%m-%d}.zip')


@routes.post('/api/semester/close')
def close_semester():
    data = body()
    if data.get('confirm') != 'CLOSE SEMESTER':
        raise PersonError('Type CLOSE SEMESTER to confirm.')
    if not auth.limiter.allow(g.user['username'], request.remote_addr):
        return jsonify(status='error', message='Too many tries. Wait a few minutes and try again.'), 429
    if database().accounts.check(g.user['username'], data.get('password')) is None:
        raise PersonError('Your password is wrong.')
    auth.limiter.succeeded(g.user['username'], request.remote_addr)
    with station.get_coordinator().lock:
        reports.close_semester(database())
        station.get_coordinator().clear()
    refresh_recognition()
    auth.record('closed the semester')
    return jsonify(status='success')
