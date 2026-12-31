"""Read a list of names and roll numbers, and show what it would change before saving it."""
import csv
import hashlib
import io
import json
import sqlite3
import zipfile

from .people import PersonError, clean_name, clean_roll, now

MAX_ROWS = 5000
MAX_UNPACKED_BYTES = 50 * 1024 * 1024
ROLL_HEADINGS = {'rollnumber', 'rollno', 'roll', 'entrynumber', 'entryno', 'id', 'studentid'}
NAME_HEADINGS = {'name', 'fullname', 'studentname'}


def _heading(value):
    return ''.join(char for char in str(value or '').casefold() if char.isalnum())


def _text(value):
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # Excel stores 2021001 as 2021001.0
    return '' if value is None else str(value).strip()


def _table(filename, data):
    if filename.lower().endswith('.xlsx'):
        from openpyxl import load_workbook
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED_BYTES:
                    raise PersonError('This spreadsheet is too large.')
            book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            try:
                for row in book.worksheets[0].iter_rows(values_only=True):
                    yield row
            finally:
                book.close()
        except PersonError:
            raise
        except Exception as exc:
            raise PersonError('This Excel file could not be read. Save it again as .xlsx or .csv.') from exc
    elif filename.lower().endswith('.csv'):
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = data.decode('cp1252', errors='replace')
        try:
            yield from csv.reader(io.StringIO(text, newline=''))
        except csv.Error as exc:
            raise PersonError('This CSV file could not be read.') from exc
    else:
        raise PersonError('Choose a .csv or .xlsx file.')


def preview(db, filename, data):
    """Check every row. Nothing is saved."""
    table = enumerate(_table(filename, data), 1)
    roll_column = name_column = None
    for line, row in table:
        if any(_text(cell) for cell in row):
            headings = [_heading(cell) for cell in row]
            roll_column = next((i for i, text in enumerate(headings) if text in ROLL_HEADINGS), None)
            name_column = next((i for i, text in enumerate(headings) if text in NAME_HEADINGS), None)
            break
    if roll_column is None or name_column is None:
        raise PersonError('The first row must have the headings "Roll number" and "Name".')

    with db.pool.get_connection() as conn:
        known = {row['roll_number']: row for row in conn.execute('SELECT roll_number, name, status FROM people WHERE roll_number IS NOT NULL')}
    rows, first_seen = [], {}
    for line, row in table:
        roll, name = (_text(row[column]) if column < len(row) else '' for column in (roll_column, name_column))
        if not roll and not name:
            continue
        if len(rows) >= MAX_ROWS:
            raise PersonError(f'The list has more than {MAX_ROWS} people. Split it into smaller files.')
        result = dict(line=line, roll_number=roll, name=name, result='new', message='')
        try:
            result['roll_number'], result['name'] = roll, name = clean_roll(roll), clean_name(name)
            if roll in first_seen:
                raise PersonError(f'Same roll number as row {first_seen[roll]}.')
            first_seen[roll] = line
            existing = known.get(roll)
            if existing and existing['status'] == 'closed':
                raise PersonError('This account is closed. Reopen it first.')
            if existing and existing['name'] == name:
                result['result'] = 'same'
            elif existing:
                result.update(result='rename', message=f"Now: {existing['name']}")
        except PersonError as exc:
            result.update(result='error', message=str(exc))
        rows.append(result)
    if not rows:
        raise PersonError('The list has no people in it.')
    counts = {kind: sum(row['result'] == kind for row in rows) for kind in ('new', 'rename', 'same', 'error')}
    # Identifies exactly this outcome, so saving can refuse if anything changed since the preview.
    token = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    return dict(rows=rows, counts=counts, token=token)


def save(db, filename, data, token):
    """Save a previewed list completely, or not at all."""
    checked = preview(db, filename, data)
    if checked['counts']['error']:
        raise PersonError('Fix the rows with errors first. Nothing was saved.')
    if checked['token'] != token:
        raise PersonError('The list or the people changed since the preview. Preview it again.')
    stamp = now()
    try:
        with db.transaction() as conn:
            conn.executemany('INSERT INTO people (roll_number, name, created_at) VALUES (?, ?, ?)',
                             [(row['roll_number'], row['name'], stamp) for row in checked['rows'] if row['result'] == 'new'])
            conn.executemany('UPDATE people SET name = ? WHERE roll_number = ?',
                             [(row['name'], row['roll_number']) for row in checked['rows'] if row['result'] == 'rename'])
    except sqlite3.IntegrityError:
        raise PersonError('Someone else changed the people just now. Preview the list again.') from None
    return checked['counts']
