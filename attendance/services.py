"""Shared attendance business logic (kept out of views so it is easy to test)."""

from datetime import timedelta

from django.conf import settings
from django.db.models import Count, Q
from django.utils import timezone

from students.models import Student
from .models import AttendanceChange, AttendanceRecord, LeaveRequest

STATUSES = ('PRESENT', 'ABSENT', 'LATE', 'LEAVE')


def ensure_records(session):
    """Create records for students that have none yet (e.g. enrolled mid-session).

    Students with an approved leave request covering the session date start as LEAVE, others ABSENT.
    """
    existing = set(session.records.values_list('student_id', flat=True))
    missing = list(Student.objects.filter(classroom=session.classroom).exclude(pk__in=existing))
    on_leave = set(
        LeaveRequest.objects.filter(
            status='APPROVED', start_date__lte=session.date, end_date__gte=session.date,
            student__in=missing,
        ).values_list('student_id', flat=True)
    )
    AttendanceRecord.objects.bulk_create(
        [AttendanceRecord(session=session, student=s, status='LEAVE' if s.pk in on_leave else 'ABSENT')
         for s in missing]
    )
    return len(missing)


def apply_leave(leave, user=None):
    """Turn already-existing ABSENT records inside an approved leave's dates into LEAVE."""
    changed = 0
    records = AttendanceRecord.objects.filter(
        student=leave.student, status='ABSENT',
        session__date__gte=leave.start_date, session__date__lte=leave.end_date,
    )
    for record in records:
        changed += set_status(record, 'LEAVE', user=user, source='SYSTEM')
    return changed


def set_status(record, new_status, user=None, source='MANUAL', distance=None):
    """Change a record's status and write an audit entry. Returns True if it changed."""
    if record.status == new_status:
        return False
    old = record.status
    record.status = new_status
    record.marked_by = user
    record.match_distance = distance
    record.save(update_fields=['status', 'marked_by', 'match_distance'])
    AttendanceChange.objects.create(
        record=record, old_status=old, new_status=new_status, changed_by=user, source=source
    )
    return True


def summarize(records):
    """Counts + attendance rate for a queryset of AttendanceRecord.

    "Attended" = PRESENT + LATE. The rate is attended / total.
    """
    agg = records.aggregate(
        total=Count('id'),
        present=Count('id', filter=Q(status='PRESENT')),
        absent=Count('id', filter=Q(status='ABSENT')),
        late=Count('id', filter=Q(status='LATE')),
        leave=Count('id', filter=Q(status='LEAVE')),
    )
    total = agg['total'] or 0
    attended = (agg['present'] or 0) + (agg['late'] or 0)
    agg['rate'] = round(attended / total * 100, 1) if total else 0.0
    return agg


def parse_days(value, default=30, maximum=730):
    try:
        days = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(days, maximum))


def start_date_for(days):
    return timezone.localdate() - timedelta(days=days)


def low_attendance_students(records, threshold=None):
    """Students whose attendance rate in `records` is below the threshold."""
    threshold = settings.LOW_ATTENDANCE_THRESHOLD if threshold is None else threshold
    rows = (
        records.values('student_id', 'student__name', 'student__roll_no', 'student__classroom__name')
        .annotate(
            total=Count('id'),
            attended=Count('id', filter=Q(status__in=['PRESENT', 'LATE'])),
            absent=Count('id', filter=Q(status='ABSENT')),
        )
        .filter(total__gt=0)
    )
    result = []
    for row in rows:
        rate = round(row['attended'] / row['total'] * 100, 1)
        if rate < threshold:
            result.append({**row, 'rate': rate})
    return sorted(result, key=lambda r: r['rate'])
