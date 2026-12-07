import base64
import json
from datetime import timedelta
from unittest.mock import patch

import cv2
import numpy as np
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from attendance.models import AttendanceChange, AttendanceRecord, AttendanceSession
from attendance.services import low_attendance_students, summarize
from students.models import ClassRoom, Student, Teacher

User = get_user_model()


def make_teacher(username, classrooms=()):
    user = User.objects.create_user(username=username, password='test-password-123', role='TEACHER')
    teacher = Teacher.objects.create(user=user, employee_id=f'E-{username}', department='Test')
    teacher.assigned_classrooms.set(classrooms)
    return user


def frame_payload():
    ok, buf = cv2.imencode('.jpg', np.zeros((120, 160, 3), dtype=np.uint8))
    return json.dumps({'frame': 'data:image/jpeg;base64,' + base64.b64encode(buf.tobytes()).decode()})


class BaseAttendanceCase(TestCase):
    def setUp(self):
        self.classroom = ClassRoom.objects.create(name='Test classroom')
        self.other_classroom = ClassRoom.objects.create(name='Other classroom')
        self.teacher_user = make_teacher('teacher', [self.classroom])
        self.outsider = make_teacher('outsider', [self.other_classroom])
        self.admin = User.objects.create_superuser('admin', 'a@example.com', 'test-password-123', role='ADMIN')
        self.student = Student.objects.create(roll_no='S001', name='Test student', classroom=self.classroom)
        self.other_student = Student.objects.create(roll_no='S002', name='Other student', classroom=self.other_classroom)
        self.session = AttendanceSession.objects.create(classroom=self.classroom, taken_by=self.teacher_user)
        self.record = AttendanceRecord.objects.create(session=self.session, student=self.student)
        self.client.force_login(self.teacher_user)


class ManualAttendanceFrontendTests(BaseAttendanceCase):
    def test_attendance_detail_renders_manual_status_controls(self):
        response = self.client.get(reverse('attendance:attendance_detail', args=[self.session.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'attendance-status-form')
        self.assertContains(response, 'value="LATE"')
        self.assertContains(response, 'value="LEAVE"')

    def test_manual_status_update_saves_tracks_teacher_and_audits(self):
        response = self.client.post(reverse('attendance:update_record_status', args=[self.record.pk]), {'status': 'LATE'})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['summary']['late'], 1)
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, 'LATE')
        self.assertEqual(self.record.marked_by, self.teacher_user)
        change = AttendanceChange.objects.get()
        self.assertEqual((change.old_status, change.new_status, change.source), ('ABSENT', 'LATE', 'MANUAL'))

    def test_invalid_status_rejected_and_get_not_allowed(self):
        url = reverse('attendance:update_record_status', args=[self.record.pk])
        self.assertEqual(self.client.post(url, {'status': 'NOPE'}).status_code, 400)
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_teacher_cannot_edit_unassigned_classroom_record(self):
        other_record = AttendanceRecord.objects.create(
            session=AttendanceSession.objects.create(classroom=self.other_classroom, taken_by=self.outsider),
            student=self.other_student,
        )
        response = self.client.post(reverse('attendance:update_record_status', args=[other_record.pk]), {'status': 'PRESENT'})
        self.assertEqual(response.status_code, 404)
        other_record.refresh_from_db()
        self.assertEqual(other_record.status, 'ABSENT')

    def test_bulk_mark_present_audits_each_change(self):
        response = self.client.post(reverse('attendance:bulk_update_status', args=[self.session.pk]), {'status': 'PRESENT'})
        self.assertRedirects(response, reverse('attendance:attendance_detail', args=[self.session.pk]))
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, 'PRESENT')
        self.assertEqual(AttendanceChange.objects.filter(source='BULK').count(), 1)

    def test_bulk_rejects_other_statuses(self):
        self.client.post(reverse('attendance:bulk_update_status', args=[self.session.pk]), {'status': 'LEAVE'})
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, 'ABSENT')


class SessionLifecycleTests(BaseAttendanceCase):
    def setUp(self):
        super().setUp()
        self.session.delete()

    def test_start_creates_session_with_absent_records(self):
        response = self.client.get(reverse('attendance:start_session', args=[self.classroom.pk]))
        session = AttendanceSession.objects.get(classroom=self.classroom)
        self.assertRedirects(response, reverse('attendance:take_attendance', args=[session.pk]))
        self.assertEqual(session.date, timezone.localdate())
        self.assertEqual(session.records.filter(status='ABSENT').count(), 1)

    def test_teacher_cannot_start_unassigned_classroom(self):
        response = self.client.get(reverse('attendance:start_session', args=[self.other_classroom.pk]))
        self.assertRedirects(response, reverse('students:classroom_list'))
        self.assertFalse(AttendanceSession.objects.exists())

    def test_end_requires_post_and_adds_missing_absent_records(self):
        self.client.get(reverse('attendance:start_session', args=[self.classroom.pk]))
        session = AttendanceSession.objects.get()
        late_joiner = Student.objects.create(roll_no='S009', name='Late joiner', classroom=self.classroom)

        self.assertEqual(self.client.get(reverse('attendance:end_attendance', args=[session.pk])).status_code, 405)
        session.refresh_from_db()
        self.assertTrue(session.is_open)

        self.client.post(reverse('attendance:end_attendance', args=[session.pk]))
        session.refresh_from_db()
        self.assertFalse(session.is_open)
        self.assertTrue(session.records.filter(student=late_joiner, status='ABSENT').exists())

    def test_ended_session_redirects_from_camera_and_can_be_reopened(self):
        self.client.get(reverse('attendance:start_session', args=[self.classroom.pk]))
        session = AttendanceSession.objects.get()
        self.client.post(reverse('attendance:end_attendance', args=[session.pk]))

        response = self.client.get(reverse('attendance:take_attendance', args=[session.pk]))
        self.assertRedirects(response, reverse('attendance:attendance_detail', args=[session.pk]))

        self.client.post(reverse('attendance:reopen_attendance', args=[session.pk]))
        session.refresh_from_db()
        self.assertTrue(session.is_open)

    def test_other_teacher_cannot_end_session(self):
        self.client.get(reverse('attendance:start_session', args=[self.classroom.pk]))
        session = AttendanceSession.objects.get()
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(reverse('attendance:end_attendance', args=[session.pk])).status_code, 404)
        session.refresh_from_db()
        self.assertTrue(session.is_open)


class ProcessFrameTests(BaseAttendanceCase):
    url = None

    def setUp(self):
        super().setUp()
        self.url = reverse('attendance:process_frame', args=[self.session.pk])

    def _post(self, detections, body=None):
        with patch('attendance.views.load_known_faces', return_value=(np.zeros((1, 4)), [self.student.pk])), \
             patch('attendance.views.recognize_faces', return_value=detections):
            return self.client.post(self.url, body or frame_payload(), content_type='application/json')

    def test_recognised_student_is_marked_present_once(self):
        det = [{'box': [10, 10, 50, 50], 'student_id': self.student.pk, 'distance': 0.21}]
        data = self._post(det).json()
        self.assertTrue(data['success'])
        self.assertEqual([s['name'] for s in data['newly_marked']], ['Test student'])
        self.assertTrue(data['faces'][0]['recognized'])
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, 'PRESENT')
        self.assertIsNone(self.record.marked_by)
        self.assertAlmostEqual(self.record.match_distance, 0.21)

        # Second sighting: no duplicate audit row, nothing newly marked
        self.assertEqual(self._post(det).json()['newly_marked'], [])
        self.assertEqual(AttendanceChange.objects.filter(source='FACE').count(), 1)

    def test_manual_late_status_is_not_overwritten_by_camera(self):
        self.record.status = 'LATE'
        self.record.save()
        self._post([{'box': [1, 1, 40, 40], 'student_id': self.student.pk, 'distance': 0.2}])
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, 'LATE')

    def test_unknown_face_is_reported_but_marks_nobody(self):
        data = self._post([{'box': [1, 1, 40, 40], 'student_id': None, 'distance': 0.9}]).json()
        self.assertFalse(data['faces'][0]['recognized'])
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, 'ABSENT')

    def test_invalid_payload_and_method(self):
        self.assertEqual(self.client.post(self.url, 'not json', content_type='application/json').status_code, 400)
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_parent_and_other_teacher_cannot_submit_frames(self):
        parent = User.objects.create_user('parent', password='test-password-123', role='PARENT')
        self.client.force_login(parent)
        self.assertEqual(self.client.post(self.url, frame_payload(), content_type='application/json').status_code, 302)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(self.url, frame_payload(), content_type='application/json').status_code, 404)
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, 'ABSENT')

    def test_ended_session_rejects_frames(self):
        self.session.end_time = timezone.now()
        self.session.save()
        self.assertEqual(self._post([]).status_code, 409)


class ReportsAndExportTests(BaseAttendanceCase):
    def setUp(self):
        super().setUp()
        self.other_session = AttendanceSession.objects.create(classroom=self.other_classroom, taken_by=self.outsider)
        AttendanceRecord.objects.create(session=self.other_session, student=self.other_student, status='PRESENT')

    def test_report_list_only_shows_own_classrooms(self):
        response = self.client.get(reverse('attendance:session_report_list'))
        self.assertContains(response, 'Test classroom')
        self.assertNotContains(response, 'Other classroom</span>')

    def test_report_detail_and_status_scoped(self):
        self.assertEqual(self.client.get(reverse('attendance:session_report_detail', args=[self.session.pk])).status_code, 200)
        for name in ('session_report_detail', 'session_status', 'export_session_csv'):
            url = reverse(f'attendance:{name}', args=[self.other_session.pk])
            self.assertEqual(self.client.get(url).status_code, 404, name)

    def test_csv_export_is_scoped_and_neutralises_formulas(self):
        self.student.name = '=HYPERLINK("http://evil")'
        self.student.save()
        body = self.client.get(reverse('attendance:export_csv')).content.decode()
        self.assertIn("'=HYPERLINK", body)
        self.assertNotIn('Other student', body)
        self.assertNotIn('S002', body)

    def test_analytics_api_is_scoped_and_structured(self):
        data = self.client.get(reverse('attendance:analytics_api_data'), {'days': 7}).json()
        self.assertEqual(data['status'], 'success')
        self.assertEqual(list(data['classroom_data']), ['Test classroom'])
        self.assertEqual(data['status_data']['PRESENT'], 0)
        self.assertEqual(len(data['trend']), 1)

    def test_analytics_page_renders_for_teacher_and_admin(self):
        self.assertEqual(self.client.get(reverse('attendance:analytics')).status_code, 200)
        self.client.force_login(self.admin)
        response = self.client.get(reverse('attendance:analytics'), {'classroom_id': self.other_classroom.pk, 'days': 90})
        self.assertContains(response, 'Other classroom')

    def test_parent_cannot_reach_staff_pages(self):
        parent = User.objects.create_user('parent', password='test-password-123', role='PARENT')
        self.client.force_login(parent)
        for name in ('session_report_list', 'analytics', 'analytics_api_data', 'export_csv'):
            self.assertEqual(self.client.get(reverse(f'attendance:{name}')).status_code, 302, name)

    def test_parent_can_export_only_own_child(self):
        parent = User.objects.create_user('parent', password='test-password-123', role='PARENT')
        self.student.parents.add(parent)
        self.client.force_login(parent)
        self.assertEqual(self.client.get(reverse('attendance:export_student_csv', args=[self.student.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('attendance:export_student_csv', args=[self.other_student.pk])).status_code, 404)

    def test_report_list_date_filter(self):
        self.session.date = timezone.localdate() - timedelta(days=40)
        self.session.save()
        response = self.client.get(reverse('attendance:session_report_list'), {'from': timezone.localdate().isoformat()})
        self.assertNotContains(response, reverse('attendance:session_report_detail', args=[self.session.pk]))


class ServiceTests(BaseAttendanceCase):
    def test_summarize_counts_late_as_attended(self):
        AttendanceRecord.objects.filter(pk=self.record.pk).update(status='LATE')
        s = summarize(AttendanceRecord.objects.all())
        self.assertEqual((s['total'], s['late'], s['rate']), (1, 1, 100.0))

    def test_low_attendance_students(self):
        low = low_attendance_students(AttendanceRecord.objects.filter(student=self.student), threshold=75)
        self.assertEqual(low[0]['student_id'], self.student.pk)
        self.assertEqual(low[0]['rate'], 0.0)
