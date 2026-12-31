"""Admin and staff accounts, logins, and who may open what."""
import hashlib
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime
from urllib.parse import urlsplit

from flask import g, jsonify, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from . import config
from .people import unused_hash

COOKIE = 'station_login'
ROLES = ('admin', 'staff')
USERNAME = re.compile(r'[a-z0-9][a-z0-9._-]{2,31}')

# Everything not listed here needs an admin, so a forgotten entry stays closed.
DOOR = {'door.page', 'door.state', 'door.pin', 'door.roll', 'door.call_staff', 'video_stream'}
PUBLIC = {'static', 'health', 'accounts.login_page', 'accounts.login'}
STAFF = {'index', 'history', 'video_stream', 'api_stats', 'api_logs',
         'people.search', 'people.details', 'people.photo',
         *DOOR, 'door.staff_page', 'door.staff_state', 'door.approve', 'door.camera_switch', 'door.guest', 'coupons.account', 'coupons.booklet', 'coupons.spend', 'coupons.undo', 'door.dismiss', 'door.not_this_person',
         'door.event_picture', 'door.attempt_picture', 'door.meal_picture',
         'accounts.logout', 'accounts.own_page', 'accounts.change_own_password'}


class AccountError(ValueError):
    """The request cannot be carried out; the message is safe to show."""


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Accounts:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def _password(password):
        if not isinstance(password, str) or not config.PASSWORD_MIN_LENGTH <= len(password) <= 200:
            raise AccountError(f'Password must have at least {config.PASSWORD_MIN_LENGTH} characters.')
        return generate_password_hash(password)

    def add(self, username, password, role):
        username = username.strip().lower() if isinstance(username, str) else ''
        if not USERNAME.fullmatch(username):
            raise AccountError('Username must have 3 to 32 letters, digits, dots, dashes or underscores.')
        if role not in ROLES:
            raise AccountError('Role must be admin or staff.')
        if isinstance(password, str) and password.lower() == username:
            raise AccountError('Password must differ from the username.')
        hashed = self._password(password)
        try:
            with self.db.transaction() as conn:
                return conn.execute('INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, ?, ?)',
                                    (username, hashed, role, datetime.now().isoformat())).lastrowid
        except sqlite3.IntegrityError:
            raise AccountError(f'"{username}" already exists.') from None

    def all(self):
        with self.db.pool.get_connection() as conn:
            return [dict(row) for row in conn.execute('SELECT id, username, role, active, created_at FROM users ORDER BY username')]

    def exist(self):
        with self.db.pool.get_connection() as conn:
            return conn.execute("SELECT 1 FROM users WHERE role = 'admin' AND active").fetchone() is not None

    def set_password(self, user_id, password):
        """Change a password and end every login of that account."""
        hashed = self._password(password)
        with self.db.transaction() as conn:
            conn.execute('DELETE FROM logins WHERE user_id = ?', (user_id,))
            return conn.execute('UPDATE users SET password_hash = ? WHERE id = ?', (hashed, user_id)).rowcount > 0

    def set_active(self, user_id, active):
        with self.db.transaction() as conn:
            changed = conn.execute('UPDATE users SET active = ? WHERE id = ?', (int(active), user_id)).rowcount > 0
            if not active:
                conn.execute('DELETE FROM logins WHERE user_id = ?', (user_id,))
                role = conn.execute('SELECT role FROM users WHERE id = ?', (user_id,)).fetchone()
                if role and role['role'] == 'admin' and conn.execute("SELECT 1 FROM users WHERE role = 'admin' AND active").fetchone() is None:
                    raise AccountError('This is the only active admin. Add another admin first.')
            return changed

    def check(self, username, password):
        """Return the account if the password is right."""
        username = username.strip().lower() if isinstance(username, str) else ''
        with self.db.pool.get_connection() as conn:
            row = conn.execute('SELECT * FROM users WHERE username = ? AND active', (username,)).fetchone()
        right = check_password_hash(row['password_hash'] if row else unused_hash(), password if isinstance(password, str) else '')
        return dict(row) if row and right else None

    def start_login(self, user_id, door=False):
        """Start a login. A door login can only show the door screen, for a whole semester."""
        hours = config.DOOR_LOGIN_DAYS * 24 if door else config.LOGIN_HOURS
        token = secrets.token_urlsafe(32)
        with self.db.transaction() as conn:
            conn.execute('DELETE FROM logins WHERE expires_at < ?', (time.time(),))
            conn.execute('INSERT INTO logins (token_hash, user_id, expires_at, scope) VALUES (?, ?, ?, ?)',
                         (hash_token(token), user_id, time.time() + hours * 3600, 'door' if door else 'person'))
        return token

    def logged_in(self, token):
        with self.db.pool.get_connection() as conn:
            row = conn.execute("""SELECT users.id, username, CASE scope WHEN 'door' THEN 'door' ELSE role END AS role FROM logins JOIN users ON users.id = user_id
                                  WHERE token_hash = ? AND expires_at > ? AND active""",
                               (hash_token(token), time.time())).fetchone()
        return dict(row) if row else None

    def end_login(self, token):
        with self.db.transaction() as conn:
            conn.execute('DELETE FROM logins WHERE token_hash = ?', (hash_token(token),))

    def record(self, username, action, target=None, detail=None):
        with self.db.transaction() as conn:
            conn.execute('INSERT INTO audit_log (timestamp, username, action, target, detail) VALUES (?, ?, ?, ?, ?)',
                         (datetime.now().isoformat(), username, action, target, detail))


class LoginLimiter:
    """Slow down password guessing, per account from one address and per address overall."""
    def __init__(self):
        self.lock = threading.Lock()
        self.tries = {}

    def allow(self, username, address):
        """Count this try, and say whether it may go ahead."""
        now = time.monotonic()
        with self.lock:
            self.tries = {key: kept for key, times in self.tries.items()
                          if (kept := [t for t in times if now - t < config.LOGIN_LOCK_SECONDS])}
            limits = {(username, address): config.LOGIN_MAX_FAILURES, (None, address): config.LOGIN_MAX_FAILURES * 4}
            if any(len(self.tries.get(key, ())) >= limit for key, limit in limits.items()):
                return False
            for key in limits:
                self.tries.setdefault(key, []).append(now)
            return True

    def succeeded(self, username, address):
        with self.lock:
            self.tries.pop((username, address), None)
            if self.tries.get((None, address)):
                self.tries[(None, address)].pop()


limiter = LoginLimiter()
door_limiter = LoginLimiter()  # Wrong PINs at the door


def refuse(status, message):
    """Answer an API call with JSON and a page with something readable."""
    if request.path.startswith('/api/'):
        return jsonify(status='error', message=message), status
    if status == 401 and request.method == 'GET':
        return redirect(url_for('accounts.login_page'))
    return render_template('refused.html', message=message), status


def install(app, get_db):
    @app.before_request
    def check_access():
        g.user = None
        if request.endpoint is None or request.endpoint == 'static':
            return None  # Unknown addresses give the normal 404.
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            # Another website cannot add this header, so it cannot act with this login.
            origin = request.headers.get('Origin')
            if request.headers.get('X-Station') != '1' or (origin and urlsplit(origin).netloc != request.host):
                return refuse(403, 'This request did not come from the station pages.')
        token = request.cookies.get(COOKIE)
        if token:
            g.user = get_db().accounts.logged_in(token)
        if request.endpoint in PUBLIC:
            return None
        if g.user is None:
            return refuse(401, 'Please sign in.')
        allowed = {'door': DOOR, 'staff': STAFF}.get(g.user['role'])
        if allowed is not None and request.endpoint not in allowed:
            if g.user['role'] == 'door' and request.endpoint == 'index':
                return redirect(url_for('door.page'))
            return refuse(403, 'Only admins can do this.')
        return None

    @app.after_request
    def protect(response):
        if request.endpoint != 'static':
            response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Content-Security-Policy'] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:"
        return response

    @app.context_processor
    def current_user():
        return {'user': g.get('user')}


def record(action, target=None, detail=None):
    """Note who did what. Call inside a request."""
    from . import app as station
    station.get_db_manager().accounts.record(g.user['username'], action, target, detail)
