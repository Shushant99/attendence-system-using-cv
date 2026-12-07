import base64
import json
import logging
from datetime import datetime

import cv2
import numpy as np
from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.permissions import classrooms_for_user, sessions_for_user, students_for_user, teacher_required
from django.contrib.auth.decorators import login_required
from students.models import ClassRoom, Student

from .exports import tabular_response
from .face_utils import load_known_faces, recognize_faces
from .notifications import notify_absentees
from .models import AttendanceChange, AttendanceRecord, AttendanceSession
from .services import (
    ensure_records, low_attendance_students, parse_days, set_status, start_date_for, summarize,
)

logger = logging.getLogger('attendance')

MAX_FRAME_BYTES = 4 * 1024 * 1024
PAGE_SIZE = 20


def _session_or_404(request, session_id):
    return get_object_or_404(
        sessions_for_user(request.user).select_related('classroom', 'taken_by'), pk=session_id
    )


def _json_error(message, status=400):
    return JsonResponse({'success': False, 'error': message}, status=status)


# ---------------------------------------------------------------------------
# Session lifecycle
# ---------------------------------------------------------------------------
@teacher_required
def start_attendance(request, classroom_id):
    """Start (or resume) today's attendance session for a classroom."""
    classroom = get_object_or_404(ClassRoom, id=classroom_id)
    if not classrooms_for_user(request.user).filter(pk=classroom.pk).exists():
        messages.error(request, 'You are not assigned to this classroom.')
        return redirect('students:classroom_list')

    today = timezone.localdate()
    existing = AttendanceSession.objects.filter(classroom=classroom, date=today).first()
    if existing:
        if existing.is_open:
            messages.info(request, f'A session for {classroom.name} already exists today. Resuming it.')
            return redirect('attendance:take_attendance', session_id=existing.id)
        messages.warning(
            request, f"Today's session for {classroom.name} has already ended. You can reopen it from here."
        )
        return redirect('attendance:attendance_detail', session_id=existing.id)

    if not Student.objects.filter(classroom=classroom).exists():
        messages.warning(request, f'{classroom.name} has no students yet. Add students first.')
        return redirect('students:classroom_list')

    with transaction.atomic():
        session = AttendanceSession.objects.create(classroom=classroom, taken_by=request.user, date=today)
        ensure_records(session)

    logger.info('Started session %s for %s by %s', session.id, classroom.name, request.user.username)
    messages.success(request, f'Attendance session started for {classroom.name}')
    return redirect('attendance:take_attendance', session_id=session.id)


@teacher_required
def take_attendance(request, session_id):
    """Live camera page."""
    session = _session_or_404(request, session_id)
    if not session.is_open:
        messages.info(request, 'This session has ended. Reopen it to use the camera again.')
        return redirect('attendance:attendance_detail', session_id=session.id)
    ensure_records(session)
    return render(request, 'attendance/take_attendance.html', {
        'session': session,
        'summary': summarize(session.records.all()),
    })


@teacher_required
@require_POST
def process_frame(request, session_id):
    """Receive a browser camera frame, recognise faces, mark matches present.

    Returns the face boxes as JSON; the browser draws them on a canvas overlay.
    """
    session = _session_or_404(request, session_id)
    if not session.is_open:
        return _json_error('Session has ended.', 409)
    if len(request.body) > MAX_FRAME_BYTES:
        return _json_error('Frame too large.', 413)

    try:
        payload = json.loads(request.body)
        image_data = payload.get('frame', '')
        if ',' in image_data:
            image_data = image_data.split(',', 1)[1]
        buffer = np.frombuffer(base64.b64decode(image_data), np.uint8)
        frame = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
    except (ValueError, TypeError, AttributeError):
        return _json_error('Invalid image payload.')
    if frame is None:
        return _json_error('Invalid image.')

    try:
        class_student_ids = list(Student.objects.filter(classroom=session.classroom).values_list('pk', flat=True))
        matrix, ids = load_known_faces(class_student_ids)
        detections = recognize_faces(frame, matrix, ids)

        students = {s.pk: s for s in Student.objects.filter(pk__in=[d['student_id'] for d in detections if d['student_id']])}
        newly_marked, faces = [], []
        for det in detections:
            student = None if det.get('spoof') else students.get(det['student_id'])
            label = student.name if student else ('Spoof suspected' if det.get('spoof') else 'Unknown')
            if student and not det.get('spoof'):
                record, _ = AttendanceRecord.objects.get_or_create(session=session, student=student)
                if record.status == 'ABSENT' and set_status(
                    record, 'PRESENT', user=None, source='FACE', distance=det['distance']
                ):
                    newly_marked.append({'id': student.pk, 'name': student.name, 'roll_no': student.roll_no})
            faces.append({
                'box': det['box'],
                'label': label,
                'recognized': student is not None,
                'spoof': bool(det.get('spoof')),
                'distance': None if det['distance'] is None else round(det['distance'], 3),
            })

        return JsonResponse({
            'success': True,
            'faces': faces,
            'frame_size': [int(frame.shape[1]), int(frame.shape[0])],
            'newly_marked': newly_marked,
            'enrolled_in_class': len(set(ids)),
            'summary': summarize(session.records.all()),
        })
    except Exception:
        logger.exception('Error processing frame for session %s', session_id)
        return _json_error('Could not process frame.', 500)


@teacher_required
@require_POST
def end_attendance(request, session_id):
    session = _session_or_404(request, session_id)
    if session.is_open:
        ensure_records(session)  # anyone with no record is explicitly ABSENT
        session.end_time = timezone.now()
        session.save(update_fields=['end_time'])
        logger.info('Ended session %s by %s', session.id, request.user.username)
        alerts = notify_absentees(session)
        messages.success(
            request,
            'Attendance session ended.' + (f' {alerts} absence alert(s) e-mailed to parents.' if alerts else ''),
        )
    return redirect('attendance:attendance_detail', session_id=session.id)


@teacher_required
@require_POST
def reopen_attendance(request, session_id):
    session = _session_or_404(request, session_id)
    if session.date != timezone.localdate() and not request.user.is_admin():
        messages.error(request, "Only today's session can be reopened (admins can reopen any).")
        return redirect('attendance:attendance_detail', session_id=session.id)
    session.end_time = None
    session.save(update_fields=['end_time'])
    messages.success(request, 'Session reopened.')
    return redirect('attendance:take_attendance', session_id=session.id)


@teacher_required
def attendance_detail(request, session_id):
    """Review and manually edit a session's records."""
    session = _session_or_404(request, session_id)
    if session.is_open:
        ensure_records(session)
    records = session.records.select_related('student__classroom', 'marked_by')
    changes = AttendanceChange.objects.filter(record__session=session).select_related(
        'record__student', 'changed_by'
    )[:15]
    return render(request, 'attendance/attendance_list.html', {
        'session': session,
        'records': records,
        'summary': summarize(session.records.all()),
        'changes': changes,
        'status_choices': AttendanceRecord.STATUS_CHOICES,
    })


@teacher_required
@require_POST
def update_record_status(request, record_id):
    """Manually change one student's status (AJAX friendly)."""
    status = request.POST.get('status')
    if status not in dict(AttendanceRecord.STATUS_CHOICES):
        return _json_error('Invalid status')

    record = get_object_or_404(
        AttendanceRecord.objects.filter(session__in=sessions_for_user(request.user)), pk=record_id
    )
    changed = set_status(record, status, user=request.user, source='MANUAL')
    logger.info('Record %s -> %s by %s (changed=%s)', record_id, status, request.user.username, changed)
    return JsonResponse({
        'success': True,
        'changed': changed,
        'summary': summarize(record.session.records.all()),
    })


@teacher_required
@require_POST
def bulk_update_status(request, session_id):
    """Mark every student in the session Present or Absent in one click."""
    session = _session_or_404(request, session_id)
    status = request.POST.get('status')
    if status not in ('PRESENT', 'ABSENT'):
        messages.error(request, 'Invalid bulk action.')
        return redirect('attendance:attendance_detail', session_id=session.id)

    ensure_records(session)
    changed = 0
    with transaction.atomic():
        for record in session.records.all():
            changed += set_status(record, status, user=request.user, source='BULK')
    messages.success(request, f'{changed} record(s) marked {status.title()}.')
    return redirect('attendance:attendance_detail', session_id=session.id)


@teacher_required
@require_GET
def session_status(request, session_id):
    """Live roster data for the camera page."""
    session = _session_or_404(request, session_id)
    present = session.records.filter(status='PRESENT').select_related('student').order_by('-timestamp')
    return JsonResponse({
        'is_open': session.is_open,
        'present_students': [
            {'id': r.id, 'roll_no': r.student.roll_no, 'name': r.student.name} for r in present
        ],
        'summary': summarize(session.records.all()),
    })


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
def _parse_date(value):
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


@teacher_required
def session_report_list(request):
    sessions = sessions_for_user(request.user).select_related('classroom', 'taken_by').annotate(
        total=Count('records'),
        present=Count('records', filter=Q(records__status='PRESENT')),
        late=Count('records', filter=Q(records__status='LATE')),
    )

    classroom_id = request.GET.get('classroom', '')
    if classroom_id.isdigit():
        sessions = sessions.filter(classroom_id=int(classroom_id))
    date_from, date_to = _parse_date(request.GET.get('from')), _parse_date(request.GET.get('to'))
    if date_from:
        sessions = sessions.filter(date__gte=date_from)
    if date_to:
        sessions = sessions.filter(date__lte=date_to)

    page = Paginator(sessions.order_by('-date', '-start_time'), PAGE_SIZE).get_page(request.GET.get('page'))
    querystring = request.GET.copy()
    querystring.pop('page', None)
    return render(request, 'attendance/report_list.html', {
        'page': page,
        'sessions': page,
        'classrooms': classrooms_for_user(request.user),
        'classroom_id': int(classroom_id) if classroom_id.isdigit() else None,
        'export_qs': 'days=30' + (f'&classroom_id={int(classroom_id)}' if classroom_id.isdigit() else ''),
        'date_from': request.GET.get('from', ''),
        'date_to': request.GET.get('to', ''),
        'querystring': querystring.urlencode(),
    })


@teacher_required
def session_report_detail(request, session_id):
    session = _session_or_404(request, session_id)
    records = session.records.select_related('student', 'marked_by')
    return render(request, 'attendance/report.html', {
        'session': session,
        'records': records,
        'summary': summarize(session.records.all()),
    })


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------
def _scoped_records(request, days, classroom_id=None):
    classrooms = classrooms_for_user(request.user)
    if classroom_id and str(classroom_id).isdigit():
        classrooms = classrooms.filter(pk=int(classroom_id))
    return AttendanceRecord.objects.filter(
        session__date__gte=start_date_for(days), session__classroom__in=classrooms
    )


@teacher_required
def attendance_analytics(request):
    days = parse_days(request.GET.get('days'))
    classroom_id = request.GET.get('classroom_id', '')
    records = _scoped_records(request, days, classroom_id)

    per_class = (
        records.values('session__classroom__name')
        .annotate(
            total=Count('id'),
            present=Count('id', filter=Q(status='PRESENT')),
            absent=Count('id', filter=Q(status='ABSENT')),
            late=Count('id', filter=Q(status='LATE')),
            leave=Count('id', filter=Q(status='LEAVE')),
        )
        .order_by('session__classroom__name')
    )
    classroom_stats = [{
        'name': row['session__classroom__name'],
        'present': row['present'], 'absent': row['absent'], 'late': row['late'],
        'leave': row['leave'], 'total': row['total'],
        'rate': round((row['present'] + row['late']) / row['total'] * 100, 1) if row['total'] else 0,
    } for row in per_class]

    return render(request, 'attendance/analytics.html', {
        'summary': summarize(records),
        'classroom_stats': classroom_stats,
        'low_students': low_attendance_students(records)[:15],
        'days': days,
        'export_qs': f'days={days}' + (f'&classroom_id={int(classroom_id)}' if classroom_id.isdigit() else ''),
        'LOW_ATTENDANCE_THRESHOLD': settings.LOW_ATTENDANCE_THRESHOLD,
        'all_classrooms': classrooms_for_user(request.user),
        'selected_classroom_id': int(classroom_id) if classroom_id.isdigit() else None,
    })


@teacher_required
@require_GET
def analytics_api_data(request):
    """JSON feed for the analytics charts (status split, per-class rates, daily trend)."""
    days = parse_days(request.GET.get('days'))
    records = _scoped_records(request, days, request.GET.get('classroom_id'))

    summary = summarize(records)
    status_data = {k.upper(): summary[k] for k in ('present', 'absent', 'late', 'leave')}

    classroom_data = {}
    for row in records.values('session__classroom__name').annotate(
        total=Count('id'), attended=Count('id', filter=Q(status__in=['PRESENT', 'LATE']))
    ):
        classroom_data[row['session__classroom__name']] = {
            'attended': row['attended'],
            'total': row['total'],
            'rate': round(row['attended'] / row['total'] * 100, 1) if row['total'] else 0,
        }

    trend = [
        {
            'date': row['session__date'].isoformat(),
            'attended': row['attended'],
            'total': row['total'],
            'rate': round(row['attended'] / row['total'] * 100, 1) if row['total'] else 0,
        }
        for row in records.values('session__date')
        .annotate(total=Count('id'), attended=Count('id', filter=Q(status__in=['PRESENT', 'LATE'])))
        .order_by('session__date')
    ]

    return JsonResponse({
        'status': 'success',
        'days': days,
        'summary': summary,
        'status_data': status_data,
        'classroom_data': classroom_data,
        'trend': trend,
    })


# ---------------------------------------------------------------------------
# Exports (CSV / Excel / PDF via ?format=)
# ---------------------------------------------------------------------------
@teacher_required
def export_attendance_csv(request):
    days = parse_days(request.GET.get('days'))
    records = _scoped_records(request, days, request.GET.get('classroom_id')).select_related(
        'student', 'session__classroom', 'marked_by'
    ).order_by('-session__date', 'session__classroom__name', 'student__roll_no')

    rows = [[
        r.session.date.strftime('%d-%m-%Y'),
        timezone.localtime(r.session.start_time).strftime('%H:%M'),
        r.session.classroom.name,
        r.student.roll_no,
        r.student.name,
        r.status,
        (r.marked_by.get_full_name() or r.marked_by.username) if r.marked_by else 'Auto',
    ] for r in records.iterator()]
    return tabular_response(
        request, f'attendance_last_{days}_days', f'Attendance - last {days} days',
        ['Date', 'Session Start', 'Classroom', 'Roll No', 'Student Name', 'Status', 'Marked By'], rows,
    )


@teacher_required
def export_session_csv(request, session_id):
    session = _session_or_404(request, session_id)
    rows = [
        [r.student.roll_no, r.student.name, r.status, timezone.localtime(r.timestamp).strftime('%H:%M:%S')]
        for r in session.records.select_related('student')
    ]
    return tabular_response(
        request, f'attendance_{session.classroom.name}_{session.date}',
        f'{session.classroom.name} - {session.date:%d %b %Y}',
        ['Roll No', 'Student Name', 'Status', 'Last Updated'], rows,
    )


@login_required
def export_student_csv(request, student_id):
    """A single student's full history - available to staff and to the student's parents."""
    student = get_object_or_404(students_for_user(request.user).select_related('classroom'), pk=student_id)
    rows = [
        [r.session.date.strftime('%d-%m-%Y'), r.status]
        for r in student.attendance_records.select_related('session').order_by('-session__date')
    ]
    return tabular_response(
        request, f'attendance_{student.roll_no}',
        f'{student.name} ({student.roll_no}) - {student.classroom.name}', ['Date', 'Status'], rows,
    )
