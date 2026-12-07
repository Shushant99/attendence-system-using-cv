from django.conf import settings
from django.db import models
from django.utils import timezone

from students.models import ClassRoom, Student


class AttendanceSession(models.Model):
    classroom = models.ForeignKey(ClassRoom, on_delete=models.CASCADE, related_name='sessions')
    # localdate (not auto_now_add) so the session date follows TIME_ZONE rather than the server clock.
    date = models.DateField(default=timezone.localdate, db_index=True)
    start_time = models.DateTimeField(auto_now_add=True)
    end_time = models.DateTimeField(blank=True, null=True)
    taken_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='attendance_sessions'
    )

    class Meta:
        ordering = ['-date', '-start_time']
        indexes = [
            models.Index(fields=['classroom', 'date']),
            models.Index(fields=['date']),
            models.Index(fields=['taken_by']),
        ]
        unique_together = ('classroom', 'date')

    def __str__(self):
        return f'{self.classroom} - {self.date}'

    @property
    def is_open(self):
        return self.end_time is None


class AttendanceRecord(models.Model):
    STATUS_CHOICES = (
        ('PRESENT', 'Present'),
        ('ABSENT', 'Absent'),
        ('LATE', 'Late'),
        ('LEAVE', 'Leave'),
    )
    session = models.ForeignKey(AttendanceSession, on_delete=models.CASCADE, related_name='records')
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='attendance_records')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='ABSENT')
    timestamp = models.DateTimeField(auto_now_add=True)
    marked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    # Cosine distance of the face match that auto-marked this record (lower = more certain).
    match_distance = models.FloatField(null=True, blank=True)

    class Meta:
        unique_together = ('session', 'student')
        ordering = ['student']
        indexes = [
            models.Index(fields=['session', 'status']),
            models.Index(fields=['student', 'session']),
        ]

    def __str__(self):
        return f'{self.student} - {self.session} - {self.status}'


class AttendanceChange(models.Model):
    """Audit trail: every status change (automatic or manual) is stored."""

    SOURCE_CHOICES = (
        ('FACE', 'Face recognition'),
        ('MANUAL', 'Manual edit'),
        ('BULK', 'Bulk action'),
        ('SYSTEM', 'System'),
    )
    record = models.ForeignKey(AttendanceRecord, on_delete=models.CASCADE, related_name='changes')
    old_status = models.CharField(max_length=10, choices=AttendanceRecord.STATUS_CHOICES)
    new_status = models.CharField(max_length=10, choices=AttendanceRecord.STATUS_CHOICES)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default='MANUAL')
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-changed_at', '-id']
        indexes = [models.Index(fields=['record', 'changed_at'])]

    def __str__(self):
        return f'{self.record_id}: {self.old_status} -> {self.new_status} ({self.source})'


class LeaveRequest(models.Model):
    """A parent asks for their child's absence to be recorded as Leave; staff approve or reject."""

    STATUS_CHOICES = (
        ('PENDING', 'Pending'),
        ('APPROVED', 'Approved'),
        ('REJECTED', 'Rejected'),
        ('CANCELLED', 'Cancelled'),
    )
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='leave_requests')
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='leave_requests'
    )
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.TextField(max_length=500)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='PENDING', db_index=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_leaves'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['student', 'start_date', 'end_date'])]

    def __str__(self):
        return f'{self.student} {self.start_date}..{self.end_date} [{self.status}]'

    @property
    def day_count(self):
        return (self.end_date - self.start_date).days + 1


class AbsenceNotification(models.Model):
    """Remembers which absences were already e-mailed so ending/reopening never double-sends."""

    record = models.OneToOneField(AttendanceRecord, on_delete=models.CASCADE, related_name='notification')
    recipients = models.CharField(max_length=500)
    success = models.BooleanField(default=False)
    error = models.CharField(max_length=300, blank=True)
    sent_at = models.DateTimeField(auto_now=True)
