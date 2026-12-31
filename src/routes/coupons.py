"""Coupon balances and the items they pay for."""
from flask import Blueprint, g, jsonify

from .. import app as station
from .. import auth
from ..coupons import rupees
from ..people import PersonError
from .people import body, label, missing, refused

routes = Blueprint('coupons', __name__)
routes.register_error_handler(PersonError, refused)


def coupons():
    return station.get_db_manager().coupons


def person_or_none(person_id):
    return station.get_db_manager().people.get(person_id)


@routes.get('/api/people/<int:person_id>/coupons')
def account(person_id):
    if person_or_none(person_id) is None:
        return missing()
    return jsonify(status='success', items=coupons().items(), **coupons().account(person_id))


@routes.post('/api/people/<int:person_id>/coupons/booklet')
def booklet(person_id):
    person = person_or_none(person_id)
    if person is None:
        return missing()
    balance = coupons().add_booklet(person_id, g.user['username'])
    auth.record('added a coupon booklet for', label(person))
    return jsonify(status='success', balance=balance, message=f'Booklet added. {rupees(balance)} left.')


@routes.post('/api/people/<int:person_id>/coupons/spend')
def spend(person_id):
    if person_or_none(person_id) is None:
        return missing()
    data = body()
    balance = coupons().spend(person_id, data.get('item_id'), data.get('quantity', 1), g.user['username'])
    return jsonify(status='success', balance=balance, message=f'Paid. {rupees(balance)} left.')


@routes.post('/api/coupons/<int:entry_id>/undo')
def undo(entry_id):
    person = person_or_none(coupons().undo(entry_id, g.user['username']))
    auth.record('undid a coupon entry of', label(person))
    return jsonify(status='success', message='Undone.')


@routes.get('/api/coupon-items')
def items():
    return jsonify(status='success', items=coupons().items(everything=True))


@routes.post('/api/coupon-items')
def add_item():
    data = body()
    auth.record('added a coupon item', coupons().add_item(data.get('name'), data.get('price')), str(data.get('price')))
    return jsonify(status='success'), 201


@routes.patch('/api/coupon-items/<int:item_id>')
def change_item(item_id):
    active = body().get('active')
    if not isinstance(active, bool):
        raise PersonError('Say whether the item is on sale.')
    auth.record('put on sale' if active else 'took off sale', coupons().set_on_sale(item_id, active))
    return jsonify(status='success')
