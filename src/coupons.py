"""Prepaid coupons: a booklet adds 500 rupees, and extras such as a samosa are paid from it.

One coupon rupee is one rupee. Amounts are paise. Entries are only ever added: undoing one adds
its opposite, so the balance is always the sum of what is written down.
"""
from datetime import datetime

from .fees import read_amount
from .people import PersonError

BOOKLET = 500_00


def rupees(paise):
    return f'{paise // 100}' if paise % 100 == 0 else f'{paise / 100:.2f}'


class Coupons:
    def __init__(self, db):
        self.db = db

    # -- items -------------------------------------------------------------
    def items(self, everything=False):
        with self.db.pool.get_connection() as conn:
            return [dict(row) for row in conn.execute(f"""SELECT id, name, price, active FROM coupon_items
                                                          {'' if everything else 'WHERE active'} ORDER BY name COLLATE NOCASE, id""")]

    def add_item(self, name, price):
        name = ' '.join(name.split()) if isinstance(name, str) else ''
        if not 1 <= len(name) <= 60:
            raise PersonError('The item needs a name of 1 to 60 characters.')
        price = read_amount(price, 'Price')
        if not 0 < price <= BOOKLET:
            raise PersonError('The price must be more than 0 and at most 500 rupees.')
        with self.db.transaction() as conn:
            if conn.execute('SELECT 1 FROM coupon_items WHERE active AND name = ? COLLATE NOCASE', (name,)).fetchone():
                raise PersonError(f'{name} is already on sale. Take it off sale first to change its price.')
            conn.execute('INSERT INTO coupon_items (name, price) VALUES (?, ?)', (name, price))
        return name

    def set_on_sale(self, item_id, active):
        """Take an item off sale or bring it back, for example samosas only on some days."""
        with self.db.transaction() as conn:
            item = conn.execute('SELECT * FROM coupon_items WHERE id = ?', (item_id,)).fetchone()
            if item is None:
                raise PersonError('This item no longer exists.')
            if active and conn.execute('SELECT 1 FROM coupon_items WHERE active AND id != ? AND name = ? COLLATE NOCASE',
                                       (item_id, item['name'])).fetchone():
                raise PersonError(f"{item['name']} is already on sale at another price.")
            conn.execute('UPDATE coupon_items SET active = ? WHERE id = ?', (int(active), item_id))
        return item['name']

    # -- balance -----------------------------------------------------------
    @staticmethod
    def _balance(conn, person_id):
        return conn.execute('SELECT COALESCE(SUM(amount), 0) FROM coupon_entries WHERE person_id = ?', (person_id,)).fetchone()[0]

    @staticmethod
    def _check_active(conn, person_id):
        person = conn.execute('SELECT status FROM people WHERE id = ?', (person_id,)).fetchone()
        if person is None or person['status'] != 'active':
            raise PersonError('This account is closed or no longer exists.')

    @staticmethod
    def _write(conn, person_id, amount, detail, username, undoes=None):
        conn.execute('INSERT INTO coupon_entries (person_id, amount, detail, username, created_at, undoes) VALUES (?, ?, ?, ?, ?, ?)',
                     (person_id, amount, detail, username, datetime.now().isoformat(), undoes))

    def add_booklet(self, person_id, username):
        with self.db.transaction() as conn:
            self._check_active(conn, person_id)
            self._write(conn, person_id, BOOKLET, 'Coupon booklet', username)
            return self._balance(conn, person_id)

    def spend(self, person_id, item_id, quantity, username):
        """Pay for an item. The balance can never go below zero."""
        if isinstance(quantity, bool) or not isinstance(quantity, int) or not 1 <= quantity <= 20:
            raise PersonError('Quantity must be 1 to 20.')
        with self.db.transaction() as conn:
            self._check_active(conn, person_id)
            item = conn.execute('SELECT * FROM coupon_items WHERE id = ? AND active', (item_id,)).fetchone()
            if item is None:
                raise PersonError('This item is not on sale now.')
            cost, balance = item['price'] * quantity, self._balance(conn, person_id)
            if cost > balance:
                raise PersonError(f'Not enough coupons: this costs {rupees(cost)} and {rupees(balance)} are left.')
            self._write(conn, person_id, -cost, item['name'] + (f' x {quantity}' if quantity > 1 else ''), username)
            return balance - cost

    def undo(self, entry_id, username):
        """Reverse one of today's entries."""
        with self.db.transaction() as conn:
            entry = conn.execute('SELECT * FROM coupon_entries WHERE id = ?', (entry_id,)).fetchone()
            if entry is None or entry['undoes']:
                raise PersonError('This entry cannot be undone.')
            if conn.execute('SELECT 1 FROM coupon_entries WHERE undoes = ?', (entry_id,)).fetchone():
                raise PersonError('This was already undone.')
            if entry['created_at'][:10] != datetime.now().date().isoformat():
                raise PersonError("Only today's entries can be undone.")
            if entry['amount'] > self._balance(conn, entry['person_id']):
                raise PersonError('Part of this booklet is already spent, so it cannot be undone.')
            self._write(conn, entry['person_id'], -entry['amount'], f"Undone: {entry['detail']}", username, entry_id)
            return entry['person_id']

    def account(self, person_id, limit=30):
        today = datetime.now().date().isoformat()
        with self.db.pool.get_connection() as conn:
            balance = self._balance(conn, person_id)
            # An undone purchase does not count as spent; an undone booklet was never spending.
            spent = -conn.execute("""SELECT COALESCE(SUM(amount), 0) FROM coupon_entries AS entry WHERE person_id = ? AND amount < 0
                                     AND undoes IS NULL AND NOT EXISTS (SELECT 1 FROM coupon_entries WHERE undoes = entry.id)""",
                                  (person_id,)).fetchone()[0]
            entries = [dict(row) for row in conn.execute("""SELECT id, amount, detail, username, created_at, undoes,
                    EXISTS (SELECT 1 FROM coupon_entries AS later WHERE later.undoes = coupon_entries.id) AS undone
                FROM coupon_entries WHERE person_id = ? ORDER BY id DESC LIMIT ?""", (person_id, limit))]
        for entry in entries:
            entry['can_undo'] = not entry['undoes'] and not entry['undone'] and entry['created_at'][:10] == today
        return dict(balance=balance, spent=spent, entries=entries)
