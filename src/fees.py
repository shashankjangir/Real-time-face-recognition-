"""Fees from meals actually eaten, beside what the old rule would charge.

Amounts are whole paise, so nothing is lost to rounding. Without a rate the answer is None,
never a guess.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from .meals import MEALS, read_day
from .people import PersonError

AMOUNTS = (*MEALS, 'fixed_monthly')


@dataclass(frozen=True)
class Fee:
    new: int = None  # Meals eaten x rate, plus the fixed charge of each month
    old: int = None  # Daily charge x days not on rebate


def read_amount(value, label):
    try:
        amount = Decimal(str(value).strip())
        if not amount.is_finite() or amount < 0 or amount > 1_000_000 or amount != amount.quantize(Decimal('0.01')):
            raise InvalidOperation
    except InvalidOperation:
        raise PersonError(f'{label} must be an amount such as 45 or 45.50.') from None
    return int(amount * 100)


def rate_on(rates, day):
    """The newest rate already valid on a day. Rates are ordered oldest first."""
    return next((rate for rate in reversed(rates) if rate['valid_from'] <= day.isoformat()), None)


def calculate(days, eaten, rebate_days, rates):
    """days: enrolled days. eaten: set of (day, meal). rebate_days: set of days."""
    new = old = 0
    months = set()
    for day in days:
        rate = rate_on(rates, day)
        meals = [meal for meal in MEALS if (day, meal) in eaten]
        if (day.year, day.month) not in months:
            months.add((day.year, day.month))
            new = None if new is None or rate is None else new + rate['fixed_monthly']
        if meals:
            new = None if new is None or rate is None else new + sum(rate[meal] for meal in meals)
        if day not in rebate_days:
            old = None if old is None or rate is None or rate['old_daily'] is None else old + rate['old_daily']
    return Fee(new, old) if days else Fee(0, 0)


class Fees:
    def __init__(self, db):
        self.db = db

    def rates(self):
        with self.db.pool.get_connection() as conn:
            return [dict(row) for row in conn.execute('SELECT * FROM fee_rates ORDER BY valid_from, id')]

    def add_rate(self, data, username):
        """Rates are only ever added, so earlier months keep the rate they had."""
        first = read_day(data.get('valid_from'), 'Start date')
        amounts = [read_amount(data.get(name), name.replace('_', ' ').capitalize()) for name in AMOUNTS]
        old = data.get('old_daily')
        old = None if old is None or not str(old).strip() else read_amount(old, 'Old daily charge')
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO fee_rates (valid_from, breakfast, lunch, dinner, fixed_monthly, old_daily, username, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (first.isoformat(), *amounts, old, username, datetime.now().isoformat()))


def month_days(first, last):
    """Every day from the first day of one month to the last day of another."""
    end = (last.replace(day=28) + timedelta(days=4)).replace(day=1)
    return [first.replace(day=1) + timedelta(days=n) for n in range((end - first.replace(day=1)).days)]


def read_month(value):
    try:
        return date.fromisoformat(f'{value}-01')
    except (TypeError, ValueError):
        raise PersonError('Choose a month.') from None
