"""Signing in and managing accounts."""
from flask import Blueprint, g, jsonify, redirect, render_template, request, url_for

from .. import app as station
from .. import auth, config

routes = Blueprint('accounts', __name__)


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise auth.AccountError('A JSON object is required.')
    return data


@routes.errorhandler(auth.AccountError)
def refused(exc):
    return jsonify(status='error', message=str(exc)), 400


@routes.get('/login')
def login_page():
    if g.user:
        return redirect(url_for('index'))
    return render_template('login.html', ready=station.get_db_manager().accounts.exist())


@routes.post('/api/login')
def login():
    data = body()
    username, password = data.get('username'), data.get('password')
    name = username.strip().lower()[:32] if isinstance(username, str) else ''
    if not auth.limiter.allow(name, request.remote_addr):
        return jsonify(status='error', message='Too many tries. Wait a few minutes and try again.'), 429
    accounts = station.get_db_manager().accounts
    user = accounts.check(username, password)
    if user is None:
        return jsonify(status='error', message='Wrong username or password.'), 401
    auth.limiter.succeeded(name, request.remote_addr)
    response = jsonify(status='success')
    response.set_cookie(auth.COOKIE, accounts.start_login(user['id']), max_age=config.LOGIN_HOURS * 3600,
                        httponly=True, samesite='Strict', secure=request.is_secure)
    accounts.record(user['username'], 'signed in')
    return response


@routes.post('/api/accounts/door-screen')
def become_door():
    """Turn this browser into the door screen. The admin is signed out of it."""
    accounts = station.get_db_manager().accounts
    auth.record('set up a door screen')
    accounts.end_login(request.cookies[auth.COOKIE])
    response = jsonify(status='success')
    response.set_cookie(auth.COOKIE, accounts.start_login(g.user['id'], door=True), max_age=config.DOOR_LOGIN_DAYS * 86400,
                        httponly=True, samesite='Strict', secure=request.is_secure)
    return response


@routes.post('/api/logout')
def logout():
    station.get_db_manager().accounts.end_login(request.cookies[auth.COOKIE])
    response = jsonify(status='success')
    response.delete_cookie(auth.COOKIE, samesite='Strict')
    return response


@routes.get('/account')
def own_page():
    return render_template('account.html', minimum=config.PASSWORD_MIN_LENGTH)


@routes.post('/api/account/password')
def change_own_password():
    data, accounts = body(), station.get_db_manager().accounts
    if not auth.limiter.allow(g.user['username'], request.remote_addr):
        return jsonify(status='error', message='Too many tries. Wait a few minutes and try again.'), 429
    if accounts.check(g.user['username'], data.get('current')) is None:
        raise auth.AccountError('Your current password is wrong.')
    auth.limiter.succeeded(g.user['username'], request.remote_addr)
    accounts.set_password(g.user['id'], data.get('new'))
    auth.record('changed own password')
    return jsonify(status='success', message='Password changed. Please sign in again.')


@routes.get('/accounts')
def page():
    return render_template('accounts.html', minimum=config.PASSWORD_MIN_LENGTH)


@routes.get('/api/accounts')
def listing():
    return jsonify(status='success', accounts=station.get_db_manager().accounts.all(), you=g.user['id'])


@routes.post('/api/accounts')
def add():
    data = body()
    user_id = station.get_db_manager().accounts.add(data.get('username'), data.get('password'), data.get('role'))
    auth.record('added account', data['username'].strip().lower(), data['role'])
    return jsonify(status='success', id=user_id), 201


@routes.patch('/api/accounts/<int:user_id>')
def change(user_id):
    data, accounts = body(), station.get_db_manager().accounts
    target = next((user for user in accounts.all() if user['id'] == user_id), None)
    if target is None:
        return jsonify(status='error', message='No such account.'), 404
    if 'password' in data:
        accounts.set_password(user_id, data['password'])
        auth.record('reset password', target['username'])
    if 'active' in data:
        if not isinstance(data['active'], bool):
            raise auth.AccountError('Active must be true or false.')
        accounts.set_active(user_id, data['active'])
        auth.record('enabled account' if data['active'] else 'disabled account', target['username'])
    return jsonify(status='success')
