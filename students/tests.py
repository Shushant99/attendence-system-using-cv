import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from attendance import face_utils
from students.encoding_utils import add_extra_samples, create_encodings_for_student
from students.forms import StudentForm, TeacherForm
from students.models import ClassRoom, Student, StudentImage, Teacher

User = get_user_model()
PASSWORD = 'test-password-123'


class TempMediaMixin:
    def setUp(self):
        super().setUp()
        self.media_root = tempfile.TemporaryDirectory()
        override = override_settings(MEDIA_ROOT=self.media_root.name)
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(self.media_root.cleanup)
        face_utils.invalidate_cache()


class CreateEncodingsForStudentTests(TempMediaMixin, TestCase):
    def setUp(self):
        super().setUp()
        classroom = ClassRoom.objects.create(name='Test classroom')
        self.student = Student.objects.create(roll_no='T001', name='Test student', classroom=classroom)
        self.student.photo.save('student.jpg', ContentFile(b'test photo'), save=True)
        self.photo_path = Path(self.student.photo.path)

    @patch('students.encoding_utils.build_embedding_for_student', return_value=True)
    def test_deletes_photo_after_embedding_is_generated(self, build_embedding):
        self.assertTrue(create_encodings_for_student(self.student))
        self.student.refresh_from_db()
        self.assertFalse(self.photo_path.exists())
        self.assertFalse(self.student.photo)
        build_embedding.assert_called_once_with(self.student)

    @patch('students.encoding_utils.build_embedding_for_student', return_value=False)
    def test_keeps_photo_when_embedding_generation_fails(self, build_embedding):
        self.assertFalse(create_encodings_for_student(self.student))
        self.student.refresh_from_db()
        self.assertTrue(self.photo_path.exists())
        self.assertTrue(self.student.photo)

    @patch('students.encoding_utils.add_sample', side_effect=[True, False])
    def test_extra_samples_count_and_cleanup(self, _add):
        uploads = [SimpleUploadedFile(f'{i}.jpg', b'x', content_type='image/jpeg') for i in range(2)]
        self.assertEqual(add_extra_samples(self.student, uploads), (1, 1))
        self.assertEqual(StudentImage.objects.count(), 0)  # nothing kept after processing


class FaceUtilsTests(TempMediaMixin, TestCase):
    def setUp(self):
        super().setUp()
        classroom = ClassRoom.objects.create(name='C')
        self.s1 = Student.objects.create(roll_no='1', name='One', classroom=classroom)
        self.s2 = Student.objects.create(roll_no='2', name='Two', classroom=classroom)

    def test_match_embedding_picks_closest_under_threshold(self):
        matrix = np.array([[1, 0, 0], [0, 1, 0]], dtype=np.float32)
        sid, dist = face_utils.match_embedding(np.array([0.99, 0.05, 0], dtype=np.float32), matrix, [10, 20], 0.65)
        self.assertEqual(sid, 10)
        self.assertLess(dist, 0.01)
        sid, _ = face_utils.match_embedding(np.array([0.7, 0.7, 0], dtype=np.float32), matrix, [10, 20], 0.1)
        self.assertIsNone(sid)  # too far from everybody
        self.assertEqual(face_utils.match_embedding(np.ones(3, dtype=np.float32), np.empty((0, 0)), [], 0.5), (None, None))

    @patch('attendance.face_utils._embed', return_value=np.array([1, 0, 0], dtype=np.float32))
    def test_add_sample_appends_and_caps_samples(self, _embed):
        image = Path(self.media_root.name) / 'face.jpg'
        image.write_bytes(b'x')
        for _ in range(face_utils.MAX_SAMPLES + 3):
            self.assertTrue(face_utils.add_sample(self.s1, str(image)))
        self.assertEqual(face_utils.count_samples(self.s1.pk), face_utils.MAX_SAMPLES)

    @patch('attendance.face_utils._embed', side_effect=ValueError('Face could not be detected'))
    def test_photo_without_face_is_rejected(self, _embed):
        image = Path(self.media_root.name) / 'blank.jpg'
        image.write_bytes(b'x')
        self.assertFalse(face_utils.add_sample(self.s1, str(image)))
        self.assertEqual(face_utils.count_samples(self.s1.pk), 0)

    def test_load_known_faces_filters_by_student_and_sees_updates(self):
        face_utils._ensure_dir()
        np.save(face_utils.encoding_path(self.s1.pk), np.array([[1, 0, 0], [0.9, 0.1, 0]], dtype=np.float32))
        np.save(face_utils.encoding_path(self.s2.pk), np.array([0, 1, 0], dtype=np.float32))  # legacy 1-D file
        matrix, ids = face_utils.load_known_faces()
        self.assertEqual(ids, [self.s1.pk, self.s1.pk, self.s2.pk])
        _, only_two = face_utils.load_known_faces([self.s2.pk])
        self.assertEqual(only_two, [self.s2.pk])
        # cache refreshes when a file changes
        np.save(face_utils.encoding_path(self.s2.pk), np.array([[0, 1, 0], [0, 0.9, 0.1]], dtype=np.float32))
        self.assertEqual(len(face_utils.load_known_faces()[1]), 4)

    def test_deleting_student_removes_face_data(self):
        face_utils._ensure_dir()
        np.save(face_utils.encoding_path(self.s1.pk), np.array([1, 0, 0], dtype=np.float32))
        path = face_utils.encoding_path(self.s1.pk)
        self.assertTrue(path.exists())
        self.s1.delete()
        self.assertFalse(path.exists())


class AccessControlTests(TempMediaMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.c1 = ClassRoom.objects.create(name='C1')
        self.c2 = ClassRoom.objects.create(name='C2')
        self.admin = User.objects.create_superuser('admin', 'a@example.com', PASSWORD, role='ADMIN')
        self.teacher_user = User.objects.create_user('teacher', 't@example.com', PASSWORD, role='TEACHER', first_name='Tess')
        self.teacher = Teacher.objects.create(user=self.teacher_user, employee_id='E1', department='D')
        self.teacher.assigned_classrooms.add(self.c1)
        self.parent = User.objects.create_user('parent', 'p@example.com', PASSWORD, role='PARENT')
        self.mine = Student.objects.create(roll_no='A1', name='Alice Mine', classroom=self.c1)
        self.other = Student.objects.create(roll_no='B1', name='Bob Other', classroom=self.c2)
        self.mine.parents.add(self.parent)

    def test_teacher_sees_only_assigned_students_and_classrooms(self):
        self.client.force_login(self.teacher_user)
        self.assertContains(self.client.get(reverse('students:student_list')), 'Alice Mine')
        self.assertNotContains(self.client.get(reverse('students:student_list')), 'Bob Other')
        classrooms = self.client.get(reverse('students:classroom_list'))
        self.assertContains(classrooms, 'C1')
        self.assertNotContains(classrooms, 'Edit')  # admin controls hidden

    def test_classroom_list_shows_real_student_counts(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('students:classroom_list'))
        self.assertContains(response, '1 student')

    def test_student_list_search_filter_and_pagination(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('students:student_list'), {'q': 'alice'})
        self.assertContains(response, 'Alice Mine')
        self.assertNotContains(response, 'Bob Other')
        response = self.client.get(reverse('students:student_list'), {'classroom': self.c2.pk})
        self.assertContains(response, 'Bob Other')
        for i in range(25):
            Student.objects.create(roll_no=f'Z{i}', name=f'Extra {i}', classroom=self.c1)
        response = self.client.get(reverse('students:student_list'))
        self.assertEqual(len(response.context['page']), 20)

    def test_student_detail_permissions(self):
        url_mine = reverse('students:student_detail', args=[self.mine.pk])
        url_other = reverse('students:student_detail', args=[self.other.pk])
        self.client.force_login(self.parent)
        self.assertEqual(self.client.get(url_mine).status_code, 200)
        self.assertEqual(self.client.get(url_other).status_code, 404)
        self.client.force_login(self.teacher_user)
        self.assertEqual(self.client.get(url_mine).status_code, 200)
        self.assertEqual(self.client.get(url_other).status_code, 404)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url_other).status_code, 200)

    def test_parent_cannot_use_admin_pages_or_lists(self):
        self.client.force_login(self.parent)
        for name in ('teacher_list', 'student_create', 'classroom_create'):
            self.assertEqual(self.client.get(reverse(f'students:{name}')).status_code, 302, name)
        self.assertRedirects(self.client.get(reverse('students:student_list')), reverse('accounts:dashboard'))

    def test_teacher_list_is_admin_only(self):
        self.client.force_login(self.teacher_user)
        self.assertEqual(self.client.get(reverse('students:teacher_list')).status_code, 302)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('students:teacher_list')), 'teacher')

    def test_student_form_links_parents_and_skips_embedding_without_photo(self):
        self.client.force_login(self.admin)
        with patch('students.views.create_encodings_for_student') as enc:
            response = self.client.post(reverse('students:student_create'), {
                'roll_no': 'N1', 'name': 'New Kid', 'classroom': self.c1.pk, 'parents': [self.parent.pk],
            })
        student = Student.objects.get(roll_no='N1')
        self.assertRedirects(response, reverse('students:student_detail', args=[student.pk]))
        self.assertEqual(list(student.parents.all()), [self.parent])
        enc.assert_not_called()

    def test_student_form_rejects_non_parent_accounts(self):
        form = StudentForm({'roll_no': 'X', 'name': 'X', 'classroom': self.c1.pk, 'parents': [self.teacher_user.pk]})
        self.assertFalse(form.is_valid())

    def test_add_samples_requires_admin_and_uses_encoder(self):
        url = reverse('students:student_add_samples', args=[self.mine.pk])
        upload = lambda: SimpleUploadedFile('f.jpg', b'x', content_type='image/jpeg')
        self.client.force_login(self.teacher_user)
        self.assertEqual(self.client.post(url, {'images': upload()}).status_code, 302)
        self.client.force_login(self.admin)
        with patch('students.views.add_extra_samples', return_value=(1, 0)) as add:
            self.client.post(url, {'images': upload()})
        add.assert_called_once()
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_reset_face_removes_embeddings(self):
        face_utils._ensure_dir()
        np.save(face_utils.encoding_path(self.mine.pk), np.array([1, 0, 0], dtype=np.float32))
        self.client.force_login(self.admin)
        self.client.post(reverse('students:student_reset_face', args=[self.mine.pk]))
        self.assertFalse(face_utils.encoding_path(self.mine.pk).exists())


class TeacherManagementTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin', 'a@example.com', PASSWORD, role='ADMIN')
        self.classroom = ClassRoom.objects.create(name='C1')
        self.client.force_login(self.admin)

    def _payload(self, **extra):
        data = {'username': 'newteacher', 'email': 'nt@example.com', 'first_name': 'New', 'last_name': 'Teacher',
                'employee_id': 'E100', 'department': 'Maths', 'phone': '', 'qualification': ''}
        data.update(extra)
        return data

    def test_create_teacher_sets_role_and_goes_to_assignment(self):
        response = self.client.post(reverse('students:teacher_create'), self._payload())
        teacher = Teacher.objects.get(employee_id='E100')
        self.assertRedirects(response, reverse('students:teacher_assign_classrooms', args=[teacher.pk]))
        self.assertEqual(teacher.user.role, 'TEACHER')
        self.assertTrue(teacher.user.has_usable_password())

    def test_duplicate_username_and_email_are_form_errors_not_500s(self):
        User.objects.create_user('taken', 'taken@example.com', PASSWORD)
        self.assertFalse(TeacherForm(self._payload(username='taken')).is_valid())
        self.assertFalse(TeacherForm(self._payload(email='TAKEN@example.com')).is_valid())

    def test_update_teacher_can_keep_own_username(self):
        self.client.post(reverse('students:teacher_create'), self._payload())
        teacher = Teacher.objects.get(employee_id='E100')
        response = self.client.post(reverse('students:teacher_update', args=[teacher.pk]), self._payload(department='Physics'))
        self.assertRedirects(response, reverse('students:teacher_list'))
        teacher.refresh_from_db()
        self.assertEqual(teacher.department, 'Physics')

    def test_assign_classrooms_ignores_invalid_ids(self):
        self.client.post(reverse('students:teacher_create'), self._payload())
        teacher = Teacher.objects.get(employee_id='E100')
        self.client.post(reverse('students:teacher_assign_classrooms', args=[teacher.pk]), {'classrooms': [self.classroom.pk, 9999]})
        self.assertEqual(list(teacher.assigned_classrooms.all()), [self.classroom])

    def test_delete_teacher_removes_user(self):
        self.client.post(reverse('students:teacher_create'), self._payload())
        teacher = Teacher.objects.get(employee_id='E100')
        self.client.post(reverse('students:teacher_delete', args=[teacher.pk]))
        self.assertFalse(User.objects.filter(username='newteacher').exists())

    def test_impersonation_round_trip(self):
        self.client.post(reverse('students:teacher_create'), self._payload())
        teacher = Teacher.objects.get(employee_id='E100')
        url = reverse('students:teacher_impersonate', args=[teacher.pk])
        self.assertEqual(self.client.get(url).status_code, 405)  # no state change on GET

        self.client.post(url)
        self.assertEqual(int(self.client.session['_auth_user_id']), teacher.user.pk)
        self.assertEqual(self.client.session['impersonator_id'], self.admin.pk)  # survives login()'s session flush
        self.assertContains(self.client.get(reverse('accounts:dashboard')), 'Stop impersonating')

        self.client.post(reverse('students:impersonate_stop'))
        self.assertEqual(int(self.client.session['_auth_user_id']), self.admin.pk)
        self.assertNotIn('impersonator_id', self.client.session)

    def test_non_admin_cannot_impersonate(self):
        self.client.post(reverse('students:teacher_create'), self._payload())
        teacher = Teacher.objects.get(employee_id='E100')
        self.client.force_login(teacher.user)
        self.client.post(reverse('students:teacher_impersonate', args=[teacher.pk]))
        self.assertNotIn('impersonator_id', self.client.session)
