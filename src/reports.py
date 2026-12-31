"""One Excel file per person, a zip for everybody, and closing a semester."""
import io
import json
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from .fees import calculate, month_days
from .meals import MEALS, SNACKS, day_text
from .people import PersonError

METHODS = {'face': '', 'pin': ' (PIN)', 'staff': ' (staff)', 'correction': ' (corrected)'}
MONEY = '#,##0.00'
MAX_MONTHS = 12


class Person:
    """One person's days, meals and fee for a period."""
    def __init__(self, row, days, records, corrections, rebates, rates, today, snacks=(), coupons=(), coupon_balance=0):
        self.coupons, self.coupon_balance = coupons, coupon_balance
        self.id, self.name, self.status = row['id'], row['name'], row['status']
        self.roll = row['roll_number']
        joined = date.fromisoformat(row['created_at'][:10])
        # A corrected meal can lie before the day the person was added here.
        first_meal = min((record['day'] for record in records), default=None)
        joined = min(joined, date.fromisoformat(first_meal)) if first_meal else joined
        left = date.fromisoformat(row['closed_at'][:10]) if row['closed_at'] else today
        self.days = [day for day in days if joined <= day <= min(left, today)]
        self.rebate = {}
        for rebate in rebates:
            for day in self.days:
                if rebate['first_day'] <= day.isoformat() <= rebate['last_day']:
                    self.rebate[day] = rebate
        self.snacks = {date.fromisoformat(row['day']): row['taken_at'][11:16] for row in snacks}
        self.meals, self.notes = {}, defaultdict(list)
        for record in records:
            day = date.fromisoformat(record['day'])
            shown = 'Yes' if record['method'] == 'correction' else record['taken_at'][11:16]
            if record['meal'] not in MEALS:
                self.notes[day].append(f'Coupon meal {shown}, from before coupons were removed')
            else:
                self.meals[day, record['meal']] = shown + METHODS[record['method']]
        for item in corrections:
            done = 'added' if item['change'] == 'add' else 'removed'
            self.notes[date.fromisoformat(item['day'])].append(f"{item['meal'].title()} {done} by {item['username']}: {item['reason']}")
        self.counts = {meal: sum(key[1] == meal for key in self.meals) for meal in MEALS}
        self.fee = calculate(self.days, set(self.meals), set(self.rebate), rates)

    @property
    def label(self):
        return self.roll or f'person-{self.id}'


def check_period(first, last):
    if last < first or (last.year - first.year) * 12 + last.month - first.month >= MAX_MONTHS:
        raise PersonError(f'Choose between 1 and {MAX_MONTHS} months.')


def load(db, first, last, person_id=None, today=None):
    """Read everything a report needs in one consistent look at the database."""
    check_period(first, last)
    days = month_days(first, last)
    period = (days[0].isoformat(), days[-1].isoformat())
    who, chosen = ('AND person_id = ?', (person_id,)) if person_id else ('', ())
    with db.transaction() as conn:
        people = conn.execute(f"SELECT * FROM people {'WHERE id = ?' if person_id else ''} ORDER BY roll_number IS NULL, roll_number, id", chosen).fetchall()
        def grouped(sql, *values):
            result = defaultdict(list)
            for row in conn.execute(sql, (*values, *chosen)):
                result[row['person_id']].append(row)
            return result
        records = grouped(f'SELECT * FROM meal_records WHERE cancelled_at IS NULL AND day BETWEEN ? AND ? {who} ORDER BY taken_at', *period)
        corrections = grouped(f'SELECT * FROM meal_corrections WHERE day BETWEEN ? AND ? {who} ORDER BY id', *period)
        snacks = grouped(f'SELECT * FROM snack_visits WHERE person_id IS NOT NULL AND day BETWEEN ? AND ? {who}', *period)
        coupons = grouped(f'SELECT * FROM coupon_entries WHERE substr(created_at, 1, 10) BETWEEN ? AND ? {who} ORDER BY id', *period)
        balances = dict(conn.execute('SELECT person_id, SUM(amount) FROM coupon_entries WHERE substr(created_at, 1, 10) <= ? GROUP BY person_id',
                                     (period[1],)).fetchall())
        rebates = grouped(f'SELECT * FROM rebates WHERE last_day >= ? AND first_day <= ? {who}', *period)
        rates = [dict(row) for row in conn.execute('SELECT * FROM fee_rates ORDER BY valid_from, id')]
    today = today or date.today()
    for row in people:
        person = Person(row, days, records[row['id']], corrections[row['id']], rebates[row['id']], rates, today, snacks[row['id']],
                        coupons[row['id']], balances.get(row['id'], 0))
        if person.days or person.meals or person.coupons:
            yield person


def write_row(sheet, values, bold=False, money=()):
    sheet.append(values)
    for number, cell in enumerate(sheet[sheet.max_row]):
        if isinstance(cell.value, str):
            cell.data_type = 's'  # Text stays text, even if it starts like a formula.
        if bold:
            cell.font = Font(bold=True)
        if number in money:
            cell.number_format = MONEY


def rupees(paise):
    return None if paise is None else paise / 100


def workbook(person, first, last):
    book = Workbook()
    sheet = book.active
    sheet.title = 'Meals'
    write_row(sheet, [person.name], bold=True)
    write_row(sheet, [f"Roll number: {person.roll or 'missing'}"])
    write_row(sheet, [f'{first:%B %Y}' if first == last else f'{first:%B %Y} to {last:%B %Y}'])
    write_row(sheet, [])
    write_row(sheet, ['Date', 'Breakfast', 'Lunch', 'Dinner', 'Snacks (free)', 'Note'], bold=True)
    sheet.freeze_panes = 'A6'
    for day in person.days:
        rebate = person.rebate.get(day)
        meals = [person.meals.get((day, meal), 'Rebate' if rebate else '-') for meal in MEALS]
        notes = list(person.notes.get(day, ()))
        if rebate:
            notes.insert(0, f"Rebate {day_text(rebate['first_day'])} to {day_text(rebate['last_day'])}: {rebate['reason']}")
        write_row(sheet, [day, *meals, person.snacks.get(day, '-'), '; '.join(notes)])
        sheet.cell(sheet.max_row, 1).number_format = 'ddd d mmm yyyy'
        sheet.cell(sheet.max_row, 1).alignment = Alignment(horizontal='left')
    write_row(sheet, [])
    write_row(sheet, ['Total', *person.counts.values(), len(person.snacks)], bold=True)
    write_row(sheet, ['Days on rebate', len(person.rebate)])
    if person.fee.new is None:
        write_row(sheet, ['Fee', 'No rate entered for this period'])
    else:
        write_row(sheet, ['Fee, rupees', rupees(person.fee.new)], bold=True, money=(1,))
        if person.fee.old is not None:
            write_row(sheet, ['Old rule would be', rupees(person.fee.old)], money=(1,))
    write_row(sheet, [f'Made {datetime.now():%d %b %Y %H:%M}. The station database is the real record.'])
    if person.coupons or person.coupon_balance:
        add_coupons(book, person)
    for column, width in enumerate((18, 17, 17, 17, 17, 60), 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    return save(book)


def add_coupons(book, person):
    """A second sheet with every booklet and purchase of the period."""
    sheet = book.create_sheet('Coupons')
    write_row(sheet, ['Date', 'Time', 'What', 'Rupees', 'Staff'], bold=True)
    for entry in person.coupons:
        write_row(sheet, [date.fromisoformat(entry['created_at'][:10]), entry['created_at'][11:16], entry['detail'],
                          rupees(entry['amount']), entry['username']], money=(3,))
    write_row(sheet, [])
    write_row(sheet, ['Left at the end', None, None, rupees(person.coupon_balance)], bold=True, money=(3,))
    for column, width in zip('ABCDE', (18, 10, 34, 12, 20)):
        sheet.column_dimensions[column].width = width


def save(book):
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


SUMMARY = ['Roll number', 'Name', 'Status', 'Days', 'On rebate', 'Breakfast', 'Lunch', 'Dinner', 'Fee', 'Old rule', 'Difference', 'Snacks (free)', 'Coupons left']


def summary_row(person):
    fee = person.fee
    difference = None if fee.new is None or fee.old is None else rupees(fee.new - fee.old)
    return [person.roll or '', person.name, person.status, len(person.days), len(person.rebate), *person.counts.values(),
            rupees(fee.new), rupees(fee.old), difference, len(person.snacks), rupees(person.coupon_balance)]


def file_name(person, first, last):
    return f'meals-{person.label}-{first:%Y-%m}' + ('' if first == last else f'-to-{last:%Y-%m}') + '.xlsx'


def add_guests(db, book, first, last):
    """A second sheet with the guest coupons of each day."""
    days = month_days(first, last)
    counts = defaultdict(int)
    with db.pool.get_connection() as conn:
        for row in conn.execute('SELECT day, meal, COUNT(*) AS number FROM guest_meals WHERE day BETWEEN ? AND ? GROUP BY day, meal',
                                (days[0].isoformat(), days[-1].isoformat())):
            counts[row['day'], row['meal']] = row['number']
    sheet = book.create_sheet('Guests')
    write_row(sheet, ['Date', 'Breakfast', 'Lunch', 'Dinner'], bold=True)
    for day in sorted({day for day, _ in counts}):
        write_row(sheet, [date.fromisoformat(day), *(counts[day, meal] for meal in MEALS)])
    write_row(sheet, ['Total', *(sum(number for (_, eaten), number in counts.items() if eaten == meal) for meal in MEALS)], bold=True)


def everyone(db, first, last, output, today=None):
    """Write a zip with a summary and one file per person."""
    book = Workbook()
    sheet = book.active
    sheet.title = 'Summary'
    write_row(sheet, SUMMARY, bold=True)
    sheet.freeze_panes = 'A2'
    count = 0
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_STORED) as archive:  # .xlsx files are already compressed.
        for person in load(db, first, last, today=today):
            archive.writestr(file_name(person, first, last), workbook(person, first, last))
            write_row(sheet, summary_row(person), money=(8, 9, 10, 12))
            count += 1
        add_guests(db, book, first, last)
        archive.writestr('summary.xlsx', save(book))
    return count


# -- semester ---------------------------------------------------------------
def _marker(conn):
    """Changes whenever anything that belongs in the exported files changes."""
    return [list(conn.execute(sql).fetchone()) for sql in (
        'SELECT COUNT(*), MAX(id), MAX(cancelled_at) FROM meal_records', 'SELECT COUNT(*), MAX(id) FROM meal_corrections',
        "SELECT COUNT(*), MAX(id), GROUP_CONCAT(last_day) FROM rebates", 'SELECT COUNT(*), MAX(id), MAX(closed_at) FROM people',
        'SELECT COUNT(*), MAX(id) FROM fee_rates', 'SELECT COUNT(*), MAX(id) FROM guest_meals',
        'SELECT COUNT(*), MAX(id) FROM snack_visits', 'SELECT COUNT(*), MAX(id) FROM coupon_entries')]


def semester(db, today=None):
    """The months with records, and whether it is time to close."""
    today = today or date.today()
    with db.pool.get_connection() as conn:
        oldest = conn.execute("""SELECT MIN(day) FROM (SELECT day FROM meal_records UNION ALL SELECT first_day FROM rebates UNION ALL SELECT day FROM guest_meals
                                 UNION ALL SELECT substr(created_at, 1, 10) FROM coupon_entries)""").fetchone()[0]
        exported = db.meals.setting('semester_export', conn=conn)
        current = _marker(conn)
    first = date.fromisoformat(oldest).replace(day=1) if oldest else None
    return dict(first=first, last=today.replace(day=1), due=bool(oldest) and today - date.fromisoformat(oldest) > timedelta(days=180),
                exported=bool(exported) and exported['marker'] == current, exported_at=exported and exported['at'])


def export_semester(db, output, today=None):
    """Export every month with records, and remember what the export contained."""
    period = semester(db, today)
    if period['first'] is None:
        raise PersonError('There are no meal records to export.')
    # Read first: a meal recorded while exporting makes this export out of date, as it should.
    with db.pool.get_connection() as conn:
        marker = _marker(conn)
    count = everyone(db, period['first'], max(period['last'], period['first']), output, today)
    db.meals.save_setting('semester_export', dict(marker=marker, at=datetime.now().isoformat()))
    return count


def close_semester(db):
    """Delete all people, faces, photos, meals and history. Accounts, meal times and rates stay."""
    with db.transaction() as conn:
        exported = db.meals.setting('semester_export', conn=conn)
        if exported is None or json.loads(json.dumps(_marker(conn))) != exported['marker']:
            raise PersonError('Something changed since the last export. Export the semester again, then close it.')
        for table in ('coupon_entries', 'snack_visits', 'guest_meals', 'meal_photos', 'meal_corrections', 'meal_records', 'rebates', 'attempts', 'person_photos',
                      'face_templates', 'access_log', 'people'):
            conn.execute(f'DELETE FROM {table}')
        conn.execute("DELETE FROM settings WHERE key = 'semester_export'")
    db.purge_deleted_data()
