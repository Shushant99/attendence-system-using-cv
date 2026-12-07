"""Tests for leave requests, e-mail alerts, exports and anti-spoofing."""
import io
from datetime import timedelta
from unittest.mock import patch

import numpy as np
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from attendance import face_utils
from attendance.models import AbsenceNotification, AttendanceRecord, AttendanceSession, LeaveRequest
from attendance.notifications import notify_absentees
from attendance.services import ensure_records
from students.models import ClassRoom, Student, Teacher

User = get_user_model()
PW = 'test-password-123'


class FeatureBase(TestCase):
    def setUp(self):
        self.classroom = ClassRoom.objects.create(name='C1')
        self.other_classroom = ClassRoom.objects.create(name='C2')
        self.teacher = User.objects.create_user('teacher', 't@x.com', PW, role='TEACHER')
        t = Teacher.objects.create(user=self.teacher, employee_id='E1', department='D')
        t.assigned_classrooms.add(self.classroom)
        self.admin = User.objects.create_superuser('admin', 'a@x.com', PW, role='ADMIN')
        self.parent = User.objects.create_user('parent', 'parent@x.com', PW, role='PARENT')
        self.stranger = User.objects.create_user('stranger', 's@x.com', PW, role='PARENT')
        self.kid = Student.objects.create(roll_no='1', name='Kid', classroom=self.classroom)
        self.kid.parents.add(self.parent)
        self.other_kid = Student.objects.create(roll_no='2', name='Other', classroom=self.other_classroom)
        self.today = timezone.localdate()


class LeaveFlowTests(FeatureBase):
    def _request(self, **extra):
        data = {'student': self.kid.pk, 'start_date': self.today, 'end_date': self.today + timedelta(days=1), 'reason': 'Fever'}
        data.update(extra)
        self.client.force_login(self.parent)
        return self.client.post(reverse('attendance:leave_create'), data)

    def test_parent_can_request_only_for_own_child(self):
        self.assertRedirects(self._request(), reverse('attendance:leave_list'))
        self.assertEqual(LeaveRequest.objects.get().requested_by, self.parent)
        response = self._request(student=self.other_kid.pk)
        self.assertEqual(response.status_code, 200)            # form error, nothing saved
        self.assertEqual(LeaveRequest.objects.count(), 1)

    def test_form_validation(self):
        self.assertEqual(self._request(end_date=self.today - timedelta(days=1)).status_code, 200)
        self.assertEqual(self._request(start_date=self.today - timedelta(days=30), end_date=self.today).status_code, 200)
        self._request()
        self.assertEqual(self._request().status_code, 200)     # overlapping duplicate
        self.assertEqual(LeaveRequest.objects.count(), 1)

    def test_approval_converts_existing_absence_and_audits(self):
        session = AttendanceSession.objects.create(classroom=self.classroom, taken_by=self.teacher)
        ensure_records(session)
        self._request()
        leave = LeaveRequest.objects.get()
        self.client.force_login(self.teacher)
        self.client.post(reverse('attendance:leave_review', args=[leave.pk]), {'decision': 'APPROVED', 'note': 'Get well'})
        leave.refresh_from_db()
        self.assertEqual((leave.status, leave.reviewed_by), ('APPROVED', self.teacher))
        self.assertEqual(session.records.get().status, 'LEAVE')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('approved', mail.outbox[0].subject)
        self.assertEqual(mail.outbox[0].to, ['parent@x.com'])

    def test_new_sessions_start_students_on_approved_leave_as_leave(self):
        LeaveRequest.objects.create(student=self.kid, requested_by=self.parent, start_date=self.today,
                                    end_date=self.today, reason='x', status='APPROVED')
        classmate = Student.objects.create(roll_no='3', name='Mate', classroom=self.classroom)
        self.client.force_login(self.teacher)
        self.client.get(reverse('attendance:start_session', args=[self.classroom.pk]))
        records = {r.student_id: r.status for r in AttendanceRecord.objects.all()}
        self.assertEqual(records[self.kid.pk], 'LEAVE')
        self.assertEqual(records[classmate.pk], 'ABSENT')

    def test_rejection_changes_nothing_and_cannot_be_redone(self):
        session = AttendanceSession.objects.create(classroom=self.classroom)
        ensure_records(session)
        self._request()
        leave = LeaveRequest.objects.get()
        self.client.force_login(self.teacher)
        url = reverse('attendance:leave_review', args=[leave.pk])
        self.client.post(url, {'decision': 'REJECTED'})
        self.client.post(url, {'decision': 'APPROVED'})
        leave.refresh_from_db()
        self.assertEqual(leave.status, 'REJECTED')
        self.assertEqual(session.records.get().status, 'ABSENT')

    def test_permissions(self):
        self._request()
        leave = LeaveRequest.objects.get()
        outsider = User.objects.create_user('t2', 't2@x.com', PW, role='TEACHER')
        Teacher.objects.create(user=outsider, employee_id='E2', department='D').assigned_classrooms.add(self.other_classroom)
        review = reverse('attendance:leave_review', args=[leave.pk])
        self.client.force_login(outsider)
        self.assertEqual(self.client.post(review, {'decision': 'APPROVED'}).status_code, 404)  # not their class
        self.client.force_login(self.parent)
        self.assertEqual(self.client.post(review, {'decision': 'APPROVED'}).status_code, 302)  # parents can't review
        leave.refresh_from_db()
        self.assertEqual(leave.status, 'PENDING')
        self.client.force_login(self.stranger)
        self.assertNotContains(self.client.get(reverse('attendance:leave_list')), 'Fever')
        self.assertEqual(self.client.post(reverse('attendance:leave_cancel', args=[leave.pk])).status_code, 404)

    def test_parent_can_cancel_own_pending_request(self):
        self._request()
        leave = LeaveRequest.objects.get()
        self.client.post(reverse('attendance:leave_cancel', args=[leave.pk]))
        leave.refresh_from_db()
        self.assertEqual(leave.status, 'CANCELLED')

    def test_staff_list_defaults_to_pending(self):
        LeaveRequest.objects.create(student=self.kid, requested_by=self.parent, start_date=self.today,
                                    end_date=self.today, reason='Pending-one')
        LeaveRequest.objects.create(student=self.kid, requested_by=self.parent, start_date=self.today + timedelta(days=5),
                                    end_date=self.today + timedelta(days=5), reason='Done-one', status='APPROVED')
        self.client.force_login(self.teacher)
        response = self.client.get(reverse('attendance:leave_list'))
        self.assertContains(response, 'Pending-one')
        self.assertNotContains(response, 'Done-one')


class AbsenceAlertTests(FeatureBase):
    def setUp(self):
        super().setUp()
        self.session = AttendanceSession.objects.create(classroom=self.classroom, taken_by=self.teacher)
        ensure_records(self.session)

    def test_ending_session_emails_parents_of_absent_students_once(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse('attendance:end_attendance', args=[self.session.pk]))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['parent@x.com'])
        self.assertIn('Kid', mail.outbox[0].subject)
        self.assertIn('leave', mail.outbox[0].body.lower())
        # reopen + end again must not send a duplicate
        self.client.post(reverse('attendance:reopen_attendance', args=[self.session.pk]))
        self.client.post(reverse('attendance:end_attendance', args=[self.session.pk]))
        self.assertEqual(len(mail.outbox), 1)

    def test_present_students_and_parentless_students_are_not_emailed(self):
        AttendanceRecord.objects.filter(student=self.kid).update(status='PRESENT')
        Student.objects.create(roll_no='9', name='No Parent', classroom=self.classroom)
        ensure_records(self.session)
        self.assertEqual(notify_absentees(self.session), 0)
        self.assertEqual(mail.outbox, [])

    @override_settings(ABSENCE_ALERTS_ENABLED=False)
    def test_can_be_disabled(self):
        self.assertEqual(notify_absentees(self.session), 0)

    def test_failed_send_is_recorded_and_retried(self):
        with patch('django.core.mail.EmailMessage.send', side_effect=OSError('smtp down')):
            self.assertEqual(notify_absentees(self.session), 0)
        self.assertFalse(AbsenceNotification.objects.get().success)
        self.assertEqual(notify_absentees(self.session), 1)
        self.assertTrue(AbsenceNotification.objects.get().success)


class ExportFormatTests(FeatureBase):
    def setUp(self):
        super().setUp()
        self.kid.name = '=SUM(1+1)'
        self.kid.save()
        session = AttendanceSession.objects.create(classroom=self.classroom, taken_by=self.teacher)
        ensure_records(session)
        self.session = session
        self.client.force_login(self.teacher)

    def test_xlsx_is_valid_and_formula_safe(self):
        from openpyxl import load_workbook
        response = self.client.get(reverse('attendance:export_session_csv', args=[self.session.pk]), {'format': 'xlsx'})
        self.assertEqual(response['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        self.assertIn('.xlsx', response['Content-Disposition'])
        ws = load_workbook(io.BytesIO(response.content)).active
        self.assertEqual([c.value for c in ws[1]], ['Roll No', 'Student Name', 'Status', 'Last Updated'])
        self.assertEqual(ws['B2'].value, "'=SUM(1+1)")
        self.assertNotEqual(ws['B2'].data_type, 'f')   # never stored as a formula

    def test_pdf_has_pdf_signature(self):
        response = self.client.get(reverse('attendance:export_csv'), {'format': 'pdf', 'days': 7})
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_unknown_format_falls_back_to_csv_and_scoping_still_applies(self):
        Student.objects.filter(pk=self.other_kid.pk).update(name='LEAKED')
        ensure_records(AttendanceSession.objects.create(classroom=self.other_classroom))
        response = self.client.get(reverse('attendance:export_csv'), {'format': 'docx'})
        self.assertIn('text/csv', response['Content-Type'])
        self.assertNotIn('LEAKED', response.content.decode())

    def test_parent_gets_pdf_for_own_child_only(self):
        self.client.force_login(self.parent)
        ok = self.client.get(reverse('attendance:export_student_csv', args=[self.kid.pk]), {'format': 'pdf'})
        self.assertTrue(ok.content.startswith(b'%PDF'))
        self.assertEqual(self.client.get(reverse('attendance:export_student_csv', args=[self.other_kid.pk])).status_code, 404)


class AntiSpoofTests(FeatureBase):
    class SpoofDetected(ValueError):
        pass

    def test_spoofed_face_is_flagged_never_matched(self):
        SpoofDetected = type('SpoofDetected', (ValueError,), {})
        frame = np.zeros((200, 200, 3), dtype=np.uint8)
        with patch('attendance.face_utils.detect_faces', return_value=[(20, 20, 100, 100)]), \
             patch('attendance.face_utils._embed', side_effect=SpoofDetected('Spoof detected')) as embed, \
             override_settings(FACE_ANTI_SPOOFING=True):
            result = face_utils.recognize_faces(frame, np.ones((1, 4), dtype=np.float32), [self.kid.pk])
        self.assertTrue(result[0]['spoof'])
        self.assertIsNone(result[0]['student_id'])
        self.assertTrue(embed.call_args.kwargs['anti_spoofing'])

    def test_flag_is_off_by_default(self):
        frame = np.zeros((200, 200, 3), dtype=np.uint8)
        with patch('attendance.face_utils.detect_faces', return_value=[(20, 20, 100, 100)]), \
             patch('attendance.face_utils._embed', return_value=np.ones(4, dtype=np.float32)) as embed:
            face_utils.recognize_faces(frame, np.ones((1, 4), dtype=np.float32), [self.kid.pk])
        self.assertFalse(embed.call_args.kwargs['anti_spoofing'])

    def test_spoof_attempt_does_not_mark_attendance(self):
        session = AttendanceSession.objects.create(classroom=self.classroom, taken_by=self.teacher)
        ensure_records(session)
        self.client.force_login(self.teacher)
        det = [{'box': [1, 1, 50, 50], 'student_id': self.kid.pk, 'distance': 0.1, 'spoof': True}]
        import base64, json, cv2
        ok, buf = cv2.imencode('.jpg', np.zeros((60, 80, 3), dtype=np.uint8))
        body = json.dumps({'frame': base64.b64encode(buf.tobytes()).decode()})
        with patch('attendance.views.load_known_faces', return_value=(np.zeros((1, 4)), [self.kid.pk])), \
             patch('attendance.views.recognize_faces', return_value=det):
            data = self.client.post(reverse('attendance:process_frame', args=[session.pk]), body, content_type='application/json').json()
        self.assertTrue(data['faces'][0]['spoof'])
        self.assertEqual(data['faces'][0]['label'], 'Spoof suspected')
        self.assertFalse(data['faces'][0]['recognized'])
        self.assertEqual(session.records.get().status, 'ABSENT')


class ThemeTests(FeatureBase):
    def test_toggle_and_no_flash_script_present(self):
        self.client.force_login(self.admin)
        html = self.client.get(reverse('accounts:dashboard')).content.decode()
        self.assertIn('id="theme-toggle"', html)
        self.assertIn("localStorage.getItem('theme')", html)
