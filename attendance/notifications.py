"""E-mail alerts to parents. (SMS can be added by writing another sender next to _send_email.)"""

import logging

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.urls import reverse

from .models import AbsenceNotification

logger = logging.getLogger('attendance')


def _link(name, *args):
    return f'{settings.SITE_URL}{reverse(name, args=args)}'


def notify_absentees(session):
    """E-mail the parents of every student marked ABSENT in `session`. Returns the number sent.

    Failures are logged and retried the next time the session is ended; successes are never repeated.
    """
    if not settings.ABSENCE_ALERTS_ENABLED:
        return 0

    records = (
        session.records.filter(status='ABSENT')
        .exclude(notification__success=True)
        .select_related('student')
        .prefetch_related('student__parents')
    )
    sent = 0
    connection = get_connection()
    for record in records:
        recipients = sorted({p.email for p in record.student.parents.all() if p.email})
        if not recipients:
            continue
        body = (
            f'Dear parent/guardian,\n\n'
            f'{record.student.name} ({session.classroom.name}) was marked ABSENT on '
            f'{session.date:%A, %d %B %Y}.\n\n'
            f'If this absence was planned or is explained, you can send a leave request here:\n'
            f'{_link("attendance:leave_create")}\n\n'
            f'View attendance history: {_link("students:student_detail", record.student.pk)}\n\n'
            f'- Smart Attendance'
        )
        message = EmailMessage(
            subject=f'{record.student.name} was absent on {session.date:%d %b %Y}',
            body=body, to=recipients, connection=connection,
        )
        try:
            message.send()
            ok, error = True, ''
            sent += 1
        except Exception as exc:  # SMTP down, bad credentials, ...
            logger.exception('Absence e-mail failed for record %s', record.pk)
            ok, error = False, str(exc)[:300]
        AbsenceNotification.objects.update_or_create(
            record=record, defaults={'recipients': ', '.join(recipients)[:500], 'success': ok, 'error': error}
        )
    logger.info('Sent %d absence alert(s) for session %s', sent, session.pk)
    return sent


def notify_leave_decision(leave):
    """Tell the requesting parent whether the leave was approved or rejected."""
    parent = leave.requested_by
    if not settings.ABSENCE_ALERTS_ENABLED or not parent or not parent.email:
        return False
    verdict = leave.get_status_display().lower()
    body = (
        f'Your leave request for {leave.student.name} ({leave.start_date:%d %b} - {leave.end_date:%d %b %Y}) '
        f'was {verdict}.\n'
        + (f'Note from the school: {leave.review_note}\n' if leave.review_note else '')
        + f'\nDetails: {_link("attendance:leave_list")}\n\n- Smart Attendance'
    )
    try:
        EmailMessage(subject=f'Leave request {verdict}', body=body, to=[parent.email]).send()
        return True
    except Exception:
        logger.exception('Leave decision e-mail failed for leave %s', leave.pk)
        return False
