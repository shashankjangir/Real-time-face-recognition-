"""Who may eat when: meal times, rebates and corrections.

check_in applies the rule table of docs/mess-system-plan.md. Face, PIN and staff approval all
go through it, so none of them can bypass a rebate or give a second meal.
"""
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .people import PersonError

MEALS = ('breakfast', 'lunch', 'dinner')  # Counted once per person and charged
SNACKS = 'snacks'  # Free, and open to everyone
SERVINGS = ('breakfast', 'lunch', SNACKS, 'dinner')
DEFAULT_TIMES = {'breakfast': ('07:30', '09:30'), 'lunch': ('12:00', '14:30'), SNACKS: ('17:00', '18:00'), 'dinner': ('19:30', '21:30')}
MODES = ('face', 'roll_face')
CLOCK = re.compile(r'([01][0-9]|2[0-3]):[0-5][0-9]')


@dataclass(frozen=True)
class Outcome:
    code: str
    opens: bool
    message: str
    record_id: int = None
    log_id: int = None
    name: str = None


def day_text(day):
    day = date.fromisoformat(day) if isinstance(day, str) else day
    return f'{day.day} {day:%b}'


def read_day(value, label='Date'):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise PersonError(f'{label} must be a date.') from None


def read_reason(value):
    reason = ' '.join(value.split()) if isinstance(value, str) else ''
    if not 3 <= len(reason) <= 200:
        raise PersonError('Give a reason of 3 to 200 characters.')
    return reason


def decide(active, rebate_until, meal, eaten):
    """The rule table for meal times, in order. Returns (code, door opens, what to record)."""
    if not active:
        return 'closed', False, None
    if rebate_until:
        return 'rebate', False, None
    if eaten:
        return 'repeat', True, None
    return 'meal', True, meal


class Meals:
    def __init__(self, db):
        self.db = db

    # -- settings ----------------------------------------------------------
    def setting(self, key, default=None, conn=None):
        def read(conn):
            row = conn.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
            return json.loads(row['value']) if row else default
        if conn:
            return read(conn)
        with self.db.pool.get_connection() as conn:
            return read(conn)

    def save_setting(self, key, value):
        with self.db.transaction() as conn:
            conn.execute('INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value',
                         (key, json.dumps(value)))

    def times(self, conn=None):
        saved = self.setting('meal_times', DEFAULT_TIMES, conn)
        return {meal: tuple(saved.get(meal, DEFAULT_TIMES[meal])) for meal in SERVINGS}

    def set_times(self, times):
        """Change the meal times from now on. Meals already recorded are not affected."""
        if not isinstance(times, dict) or set(times) != set(SERVINGS):
            raise PersonError('Give a start and end for breakfast, lunch, snacks and dinner.')
        checked, previous_end = {}, '00:00'
        for meal in SERVINGS:
            pair = times[meal]
            if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not all(isinstance(t, str) and CLOCK.fullmatch(t) for t in pair):
                raise PersonError(f'{meal.title()} needs a start and end such as 07:30.')
            start, end = pair
            if not start < end:
                raise PersonError(f'{meal.title()} must end after it starts.')
            if start < previous_end:
                raise PersonError(f'{meal.title()} starts before the previous meal ends.')
            checked[meal], previous_end = (start, end), end
        self.save_setting('meal_times', checked)

    def mode(self):
        return self.setting('mode', 'face')

    def set_mode(self, mode):
        if mode not in MODES:
            raise PersonError('Unknown station mode.')
        self.save_setting('mode', mode)

    @staticmethod
    def meal_at(times, moment):
        """The meal being served. The start counts, the end does not."""
        clock = f'{moment:%H:%M}'
        return next((meal for meal in SERVINGS if times[meal][0] <= clock < times[meal][1]), None)

    @staticmethod
    def next_meal(times, moment):
        clock = f'{moment:%H:%M}'
        return next((meal for meal in SERVINGS if clock < times[meal][0]), SERVINGS[0])

    def closed_message(self, times=None, moment=None):
        times, moment = times or self.times(), moment or datetime.now()
        following = self.next_meal(times, moment)
        return f'The mess is closed. {following.title()} from {times[following][0]}.'

    def serving(self, moment=None):
        """The meal being served now, or None while the mess is closed."""
        return self.meal_at(self.times(), moment or datetime.now())

    # -- checking in -------------------------------------------------------
    def check_in(self, person_id, method, moment=None, username=None, photo=None, session_id=None,
                 event_key=None, action_outcome='not_requested', distance=0.0, confidence=1.0):
        """Decide and record one arrival. Everything is saved together, or an error is raised."""
        moment = moment or datetime.now()
        today, stamp = moment.date().isoformat(), moment.isoformat()
        with self.db.transaction() as conn:
            person = conn.execute('SELECT * FROM people WHERE id = ?', (person_id,)).fetchone()
            if person is None:
                raise PersonError('This person no longer exists.')
            times = self.times(conn)
            meal = self.meal_at(times, moment)
            if meal is None:
                raise PersonError(self.closed_message(times, moment))  # Nobody checks in, and nothing is recorded.
            if meal == SNACKS:
                return self._snacks(conn, person_id, person['name'], method, stamp, username, session_id, event_key, action_outcome)
            rebate = conn.execute('SELECT last_day FROM rebates WHERE person_id = ? AND ? BETWEEN first_day AND last_day',
                                  (person_id, today)).fetchone()
            eaten = conn.execute("""SELECT 1 FROM meal_records WHERE person_id = ? AND day = ? AND meal = ?
                                             AND cancelled_at IS NULL""", (person_id, today, meal)).fetchone()
            code, opens, record = decide(person['status'] == 'active', rebate and rebate['last_day'], meal, eaten)
            message = {'closed': 'Please see staff',
                       'rebate': f"Rebate active until {day_text(rebate['last_day'])}" if rebate else '',
                       'repeat': 'Already eaten', 'meal': f'{meal.title()} counted'}[code]
            record_id = None
            if record:
                record_id = conn.execute("""INSERT INTO meal_records (person_id, day, meal, method, username, taken_at)
                                            VALUES (?, ?, ?, ?, ?, ?)""", (person_id, today, record, method, username, stamp)).lastrowid
                if photo:
                    conn.execute('INSERT INTO meal_photos (record_id, jpeg, taken_at) VALUES (?, ?, ?)', (record_id, photo, stamp))
            elif code in ('closed', 'rebate'):
                conn.execute('INSERT INTO attempts (taken_at, reason, person_id, jpeg) VALUES (?, ?, ?, ?)', (stamp, code, person_id, photo))
            log_id = self.db.log_recognition(person_id, person['name'], confidence, distance, 'verified' if opens else 'rejected',
                                             session_id=session_id, decision='allow' if opens else 'deny', reason=code,
                                             action_outcome=action_outcome if opens else 'not_requested',
                                             action_detail=f'{method} by {username}' if username else method,
                                             event_key=event_key, conn=conn, now=stamp)
        return Outcome(code, opens, message, record_id, log_id, person['name'])

    def _snacks(self, conn, person_id, name, method, stamp, username=None, session_id=None, event_key=None, action_outcome='not_requested'):
        """Everyone may enter, also on rebate or not enrolled. An enrolled person counts once a day."""
        conn.execute('INSERT OR IGNORE INTO snack_visits (person_id, day, taken_at) VALUES (?, ?, ?)', (person_id, stamp[:10], stamp))
        log_id = self.db.log_recognition(person_id, name, 1.0, 0.0, 'verified', session_id=session_id, decision='allow', reason=SNACKS,
                                         action_outcome=action_outcome, action_detail=f'{method} by {username}' if username else method,
                                         event_key=event_key, conn=conn, now=stamp)
        return Outcome(SNACKS, True, 'Enjoy your snacks', None, log_id, name)

    def snack_visitor(self, moment=None, **details):
        """Let in someone the camera does not know, during snacks only."""
        moment = moment or datetime.now()
        with self.db.transaction() as conn:
            times = self.times(conn)
            if self.meal_at(times, moment) != SNACKS:
                raise PersonError('Snacks are over.')
            return self._snacks(conn, None, 'Welcome', 'face', moment.isoformat(), **details)

    def guest(self, username, moment=None, session_id=None, event_key=None, action_outcome='not_requested'):
        """Count one paper coupon from someone who is not enrolled, during a meal."""
        moment = moment or datetime.now()
        stamp = moment.isoformat()
        with self.db.transaction() as conn:
            times = self.times(conn)
            meal = self.meal_at(times, moment)
            if meal is None:
                raise PersonError(self.closed_message(times, moment))
            if meal == SNACKS:
                raise PersonError('Snacks are free for everyone, so no coupon is needed.')
            conn.execute('INSERT INTO guest_meals (day, meal, username, taken_at) VALUES (?, ?, ?, ?)',
                         (moment.date().isoformat(), meal, username, stamp))
            log_id = self.db.log_recognition(None, 'Guest', 1.0, 0.0, 'verified', session_id=session_id, decision='allow',
                                             reason='guest', action_outcome=action_outcome, action_detail=f'staff by {username}',
                                             event_key=event_key, conn=conn, now=stamp)
        return Outcome('guest', True, f'Guest {meal} counted', None, log_id, 'Guest')

    def save_attempt(self, reason, photo=None, person_id=None, moment=None):
        with self.db.transaction() as conn:
            conn.execute('INSERT INTO attempts (taken_at, reason, person_id, jpeg) VALUES (?, ?, ?, ?)',
                         ((moment or datetime.now()).isoformat(), reason, person_id, photo))

    # -- corrections -------------------------------------------------------
    @staticmethod
    def _cancel(conn, record, reason, username, stamp):
        conn.execute('UPDATE meal_records SET cancelled_at = ? WHERE id = ?', (stamp, record['id']))
        conn.execute("""INSERT INTO meal_corrections (person_id, day, meal, change, reason, username, created_at)
                        VALUES (?, ?, ?, 'remove', ?, ?, ?)""", (record['person_id'], record['day'], record['meal'], reason, username, stamp))

    def not_this_person(self, record_id, username, moment=None):
        """Staff saw that somebody else was counted: cancel today's meal and keep the photo as an attempt."""
        moment = moment or datetime.now()
        with self.db.transaction() as conn:
            record = conn.execute('SELECT * FROM meal_records WHERE id = ? AND cancelled_at IS NULL', (record_id,)).fetchone()
            if record is None:
                raise PersonError('This meal was already cancelled.')
            if record['day'] != moment.date().isoformat():
                raise PersonError("Only today's meals can be cancelled here. Ask an admin for a correction.")
            self._cancel(conn, record, 'Not this person', username, moment.isoformat())
            photo = conn.execute('SELECT jpeg FROM meal_photos WHERE record_id = ?', (record_id,)).fetchone()
            conn.execute("INSERT INTO attempts (taken_at, reason, person_id, jpeg) VALUES (?, 'not_this_person', ?, ?)",
                         (moment.isoformat(), record['person_id'], photo and photo['jpeg']))
        return record['person_id']

    def correct(self, person_id, day, meal, change, reason, username, moment=None):
        """Add a missing meal or remove a wrong one, always with a reason."""
        moment = moment or datetime.now()
        day, reason = read_day(day), read_reason(reason)
        if meal not in MEALS or change not in ('add', 'remove'):
            raise PersonError('Choose a meal and whether to add or remove it.')
        if day > moment.date():
            raise PersonError('This day has not happened yet.')
        day, stamp = day.isoformat(), moment.isoformat()
        with self.db.transaction() as conn:
            if conn.execute('SELECT 1 FROM people WHERE id = ?', (person_id,)).fetchone() is None:
                raise PersonError('This person no longer exists.')
            record = conn.execute("""SELECT * FROM meal_records WHERE person_id = ? AND day = ? AND meal = ?
                                     AND cancelled_at IS NULL ORDER BY id DESC""", (person_id, day, meal)).fetchone()
            if change == 'remove':
                if record is None:
                    raise PersonError('No such meal is recorded on that day.')
                self._cancel(conn, record, reason, username, stamp)
                return
            if record:
                raise PersonError('This meal is already recorded on that day.')
            if conn.execute('SELECT 1 FROM rebates WHERE person_id = ? AND ? BETWEEN first_day AND last_day', (person_id, day)).fetchone():
                raise PersonError('This person was on rebate that day. End or change the rebate first.')
            conn.execute("""INSERT INTO meal_records (person_id, day, meal, method, username, taken_at)
                            VALUES (?, ?, ?, 'correction', ?, ?)""", (person_id, day, meal, username, stamp))
            conn.execute("""INSERT INTO meal_corrections (person_id, day, meal, change, reason, username, created_at)
                            VALUES (?, ?, ?, 'add', ?, ?, ?)""", (person_id, day, meal, reason, username, stamp))

    # -- rebates -----------------------------------------------------------
    def add_rebate(self, person_id, first_day, last_day, reason, username):
        first, last, reason = read_day(first_day, 'First day'), read_day(last_day, 'Last day'), read_reason(reason)
        if last < first:
            raise PersonError('The last day is before the first day.')
        if (last - first).days > 366:
            raise PersonError('A rebate can last at most one year.')
        period = (person_id, last.isoformat(), first.isoformat())
        with self.db.transaction() as conn:
            person = conn.execute('SELECT status FROM people WHERE id = ?', (person_id,)).fetchone()
            if person is None or person['status'] != 'active':
                raise PersonError('This account is closed or no longer exists.')
            other = conn.execute('SELECT * FROM rebates WHERE person_id = ? AND first_day <= ? AND last_day >= ?', period).fetchone()
            if other:
                raise PersonError(f"This overlaps the rebate from {day_text(other['first_day'])} to {day_text(other['last_day'])}.")
            meal = conn.execute("""SELECT day, meal FROM meal_records WHERE person_id = ? AND day <= ? AND day >= ?
                                   AND cancelled_at IS NULL ORDER BY day""", period).fetchone()
            if meal:
                raise PersonError(f"They already had a {meal['meal']} meal on {day_text(meal['day'])}. Start the rebate later.")
            return conn.execute("""INSERT INTO rebates (person_id, first_day, last_day, reason, username, created_at)
                                   VALUES (?, ?, ?, ?, ?, ?)""", (person_id, first.isoformat(), last.isoformat(), reason, username,
                                                                  datetime.now().isoformat())).lastrowid

    def end_rebate(self, rebate_id, username, moment=None):
        """Let the person eat again from today. Days already passed stay on rebate."""
        today = (moment or datetime.now()).date()
        with self.db.transaction() as conn:
            rebate = conn.execute('SELECT * FROM rebates WHERE id = ?', (rebate_id,)).fetchone()
            if rebate is None or rebate['last_day'] < today.isoformat():
                raise PersonError('This rebate is already over.')
            if rebate['first_day'] >= today.isoformat():
                conn.execute('DELETE FROM rebates WHERE id = ?', (rebate_id,))
            else:
                conn.execute('UPDATE rebates SET last_day = ?, ended_by = ? WHERE id = ?',
                             ((today - timedelta(days=1)).isoformat(), username, rebate_id))
            return rebate['person_id']

    def rebates(self, person_id):
        with self.db.pool.get_connection() as conn:
            return [dict(row) for row in conn.execute("""SELECT id, first_day, last_day, reason, username, ended_by FROM rebates
                                                         WHERE person_id = ? ORDER BY first_day DESC""", (person_id,))]

    # -- today -------------------------------------------------------------
    def today(self, moment=None):
        day = (moment or datetime.now()).date().isoformat()
        with self.db.pool.get_connection() as conn:
            counts = dict(conn.execute("""SELECT meal, COUNT(*) FROM meal_records WHERE day = ? AND cancelled_at IS NULL
                                          GROUP BY meal""", (day,)).fetchall())
            guests = conn.execute('SELECT COUNT(*) FROM guest_meals WHERE day = ?', (day,)).fetchone()[0]
            snacks = conn.execute('SELECT COUNT(*) FROM snack_visits WHERE day = ?', (day,)).fetchone()[0]
            active = conn.execute("SELECT COUNT(*) FROM people WHERE status = 'active'").fetchone()[0]
            away = conn.execute("""SELECT COUNT(DISTINCT person_id) FROM rebates JOIN people ON people.id = person_id
                                   WHERE status = 'active' AND ? BETWEEN first_day AND last_day""", (day,)).fetchone()[0]
        return dict(day=day, counts={meal: counts.get(meal, 0) for meal in MEALS}, guests=guests, snacks=snacks, active=active, on_rebate=away)

    def attempts(self, limit=20):
        with self.db.pool.get_connection() as conn:
            return [dict(row) for row in conn.execute("""SELECT attempts.id, taken_at, reason, name, roll_number, jpeg IS NOT NULL AS has_photo
                FROM attempts LEFT JOIN people ON people.id = person_id ORDER BY attempts.id DESC LIMIT ?""", (limit,))]

    def picture(self, table, key, number):
        with self.db.pool.get_connection() as conn:
            row = conn.execute(f'SELECT jpeg FROM {table} WHERE {key} = ?', (number,)).fetchone()
        return bytes(row['jpeg']) if row and row['jpeg'] else None

    def clock_problem(self, moment=None):
        """Meals would land on the wrong day if the clock went back, for example after a power cut."""
        with self.db.pool.get_connection() as conn:
            latest = conn.execute('SELECT MAX(taken_at) FROM meal_records').fetchone()[0]
        moment = moment or datetime.now()
        if latest and datetime.fromisoformat(latest) > moment + timedelta(minutes=5):
            return f'The clock shows {moment:%d %b %Y %H:%M}, but later meals are already recorded. Set the right time.'
        return None

    def clear_old_photos(self, meal_days, attempt_days, moment=None):
        moment = moment or datetime.now()
        with self.db.transaction() as conn:
            removed = conn.execute('DELETE FROM meal_photos WHERE taken_at < ?', ((moment - timedelta(days=meal_days)).isoformat(),)).rowcount
            removed += conn.execute('DELETE FROM attempts WHERE taken_at < ?', ((moment - timedelta(days=attempt_days)).isoformat(),)).rowcount
        if removed:
            self.db.purge_deleted_data()
        return removed
