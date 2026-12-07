"""Bulk student import from CSV / XLSX."""

import csv
import io
from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.db import transaction

from .models import ClassRoom, Student

User = get_user_model()

MAX_ROWS = 2000
MAX_BYTES = 2 * 1024 * 1024
TEMPLATE_HEADERS = ['roll_no', 'name', 'classroom', 'parent_username']

_ALIASES = {
    'roll_no': {'roll_no', 'rollno', 'roll', 'roll_number', 'rollnumber', 'roll_no.'},
    'name': {'name', 'student_name', 'student', 'full_name'},
    'classroom': {'classroom', 'class', 'class_name', 'section', 'classroom_name'},
    'parent_username': {'parent_username', 'parent', 'parent_user', 'parent_email', 'guardian'},
}


class ImportFileError(Exception):
    """The file itself could not be read (wrong type, too big, missing columns)."""


@dataclass
class ImportResult:
    created: int = 0
    updated: int = 0
    skipped: int = 0
    classrooms_created: int = 0
    errors: list = field(default_factory=list)   # [(row_number, message)]
    dry_run: bool = False

    @property
    def ok(self):
        return not self.errors


def _normalise(header):
    key = str(header or '').strip().lower().replace(' ', '_').replace('-', '_')
    for canonical, names in _ALIASES.items():
        if key in names:
            return canonical
    return None


def read_rows(upload):
    """Return a list of dicts with canonical keys, from an uploaded .csv or .xlsx file."""
    if upload.size > MAX_BYTES:
        raise ImportFileError('File is too large (max 2 MB).')
    name = upload.name.lower()
    raw = upload.read()

    if name.endswith('.xlsx'):
        from openpyxl import load_workbook
        try:
            sheet = load_workbook(io.BytesIO(raw), read_only=True, data_only=True).active
            table = [list(r) for r in sheet.iter_rows(values_only=True)]
        except Exception as exc:
            raise ImportFileError(f'Could not read the Excel file: {exc}')
    elif name.endswith('.csv'):
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw.decode('latin-1')
        table = list(csv.reader(io.StringIO(text)))
    else:
        raise ImportFileError('Upload a .csv or .xlsx file.')

    table = [r for r in table if any(str(c).strip() for c in r if c is not None)]
    if not table:
        raise ImportFileError('The file is empty.')
    columns = [_normalise(h) for h in table[0]]
    missing = {'roll_no', 'name', 'classroom'} - set(columns)
    if missing:
        raise ImportFileError(
            'Missing column(s): ' + ', '.join(sorted(missing)) + '. Expected: ' + ', '.join(TEMPLATE_HEADERS) + '.'
        )
    if len(table) - 1 > MAX_ROWS:
        raise ImportFileError(f'Too many rows (max {MAX_ROWS} per file).')

    rows = []
    for line_no, raw_row in enumerate(table[1:], start=2):
        row = {'_line': line_no}
        for col, value in zip(columns, raw_row):
            if col:
                if isinstance(value, float) and value.is_integer():   # Excel turns 101 into 101.0
                    value = int(value)
                row[col] = '' if value is None else str(value).strip()
        rows.append(row)
    return rows


def import_students(rows, create_classrooms=False, update_existing=False, skip_invalid=False, dry_run=False):
    """Validate rows and (unless dry_run) save them. Atomic: any error aborts everything unless skip_invalid."""
    result = ImportResult(dry_run=dry_run)
    classrooms = {c.name.lower(): c for c in ClassRoom.objects.all()}
    existing = {s.roll_no: s for s in Student.objects.all()}
    seen, planned = set(), []

    for row in rows:
        line = row['_line']
        roll, name, cls = row.get('roll_no', ''), row.get('name', ''), row.get('classroom', '')
        problems = []
        if not roll or not roll.isalnum():
            problems.append('roll_no must be letters/numbers only')
        elif roll in seen:
            problems.append(f'roll_no {roll} appears twice in the file')
        if not name:
            problems.append('name is required')
        if not cls:
            problems.append('classroom is required')
        elif cls.lower() not in classrooms and not create_classrooms:
            problems.append(f'classroom "{cls}" does not exist (tick "create missing classrooms")')

        parent = None
        ident = row.get('parent_username', '')
        if ident:
            parent = User.objects.filter(role='PARENT').filter(username__iexact=ident).first() \
                or User.objects.filter(role='PARENT', email__iexact=ident).first()
            if not parent:
                problems.append(f'no parent account "{ident}" (parents must register first)')

        if roll in existing and not update_existing and not problems:
            result.skipped += 1
            seen.add(roll)
            continue
        if problems:
            result.errors.append((line, '; '.join(problems)))
            continue
        seen.add(roll)
        planned.append((roll, name, cls, parent))

    if result.errors and not skip_invalid:
        return result  # nothing is saved if anything is wrong
    if dry_run:
        for roll, *_ in planned:
            result.updated += roll in existing
            result.created += roll not in existing
        return result

    with transaction.atomic():
        for roll, name, cls, parent in planned:
            classroom = classrooms.get(cls.lower())
            if classroom is None:
                classroom = ClassRoom.objects.create(name=cls)
                classrooms[cls.lower()] = classroom
                result.classrooms_created += 1
            student = existing.get(roll)
            if student:
                student.name, student.classroom = name, classroom
                student.save(update_fields=['name', 'classroom'])
                result.updated += 1
            else:
                student = Student.objects.create(roll_no=roll, name=name, classroom=classroom)
                existing[roll] = student
                result.created += 1
            if parent:
                student.parents.add(parent)
    return result
