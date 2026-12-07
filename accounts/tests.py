from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from attendance.models import AttendanceRecord, AttendanceSession
from students.models import ClassRoom, Student

User = get_user_model()


class UserManagementFrontendTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username='admin', email='admin@example.com', password='test-password', role='ADMIN',
        )
        self.managed_user = User.objects.create_user(
            username='teacher-user', email='teacher@example.com', password='test-password', role='PARENT',
        )
        self.client.force_login(self.admin)

    def test_user_list_and_role_form_render(self):
        response = self.client.get(reverse('accounts:user_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.managed_user.username)
        self.assertContains(response, reverse('accounts:user_role_update', args=[self.managed_user.pk]))

        response = self.client.get(reverse('accounts:user_role_update', args=[self.managed_user.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Save role')
        # Regression: the navbar must keep showing the signed-in admin, not the edited user.
        self.assertEqual(response.context['user'], self.admin)

    def test_role_update_and_user_delete_from_list_actions(self):
        response = self.client.post(reverse('accounts:user_role_update', args=[self.managed_user.pk]), {'role': 'TEACHER'})
        self.assertRedirects(response, reverse('accounts:user_list'))
        self.managed_user.refresh_from_db()
        self.assertEqual(self.managed_user.role, 'TEACHER')

        response = self.client.post(reverse('accounts:user_delete', args=[self.managed_user.pk]))
        self.assertRedirects(response, reverse('accounts:user_list'))
        self.assertFalse(User.objects.filter(pk=self.managed_user.pk).exists())

    def test_user_list_template_prevents_self_role_and_delete_actions(self):
        response = self.client.get(reverse('accounts:user_list'))
        self.assertContains(response, 'Current account')
        self.assertNotContains(response, reverse('accounts:user_delete', args=[self.admin.pk]))

    def test_user_list_search_and_role_filter(self):
        response = self.client.get(reverse('accounts:user_list'), {'q': 'teacher-user'})
        self.assertContains(response, 'teacher-user')
        response = self.client.get(reverse('accounts:user_list'), {'role': 'ADMIN'})
        self.assertNotContains(response, 'teacher-user')


class AuthFlowTests(TestCase):
    def test_register_enforces_password_validators(self):
        data = {'username': 'newbie', 'email': 'n@example.com', 'password': 'short', 'password_confirm': 'short'}
        response = self.client.post(reverse('accounts:register'), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='newbie').exists())

        data.update(password='a-Long-Passphrase-9', password_confirm='a-Long-Passphrase-9')
        self.assertRedirects(self.client.post(reverse('accounts:register'), data), reverse('accounts:login'))
        self.assertEqual(User.objects.get(username='newbie').role, 'PARENT')

    def test_logout_requires_post(self):
        user = User.objects.create_user('u', password='test-password-123')
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse('accounts:logout')).status_code, 405)
        self.assertRedirects(self.client.post(reverse('accounts:logout')), reverse('accounts:login'))

    def test_login_next_only_follows_local_urls(self):
        User.objects.create_user('u', password='test-password-123')
        response = self.client.post(reverse('accounts:login'), {'username': 'u', 'password': 'test-password-123', 'next': 'https://evil.example'})
        self.assertRedirects(response, reverse('accounts:dashboard'))

    def test_password_change_keeps_user_signed_in(self):
        user = User.objects.create_user('u', password='old-password-123')
        self.client.force_login(user)
        response = self.client.post(reverse('accounts:password_change'), {
            'old_password': 'old-password-123', 'new_password1': 'Brand-New-Pass-77', 'new_password2': 'Brand-New-Pass-77',
        })
        self.assertRedirects(response, reverse('accounts:dashboard'))
        user.refresh_from_db()
        self.assertTrue(user.check_password('Brand-New-Pass-77'))
        self.assertEqual(self.client.get(reverse('accounts:dashboard')).status_code, 200)

    def test_anonymous_is_redirected_to_login(self):
        self.assertEqual(self.client.get(reverse('accounts:dashboard')).status_code, 302)


class DashboardTests(TestCase):
    def setUp(self):
        self.classroom = ClassRoom.objects.create(name='C1')
        self.student = Student.objects.create(roll_no='R1', name='Kid One', classroom=self.classroom)
        self.admin = User.objects.create_superuser('admin', 'a@example.com', 'test-password-123', role='ADMIN')

    def test_admin_dashboard_shows_totals(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('accounts:dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['totals']['students'], 1)

    def test_parent_dashboard_shows_only_linked_children(self):
        parent = User.objects.create_user('parent', password='test-password-123', role='PARENT')
        stranger = Student.objects.create(roll_no='R2', name='Not Mine', classroom=self.classroom)
        self.student.parents.add(parent)
        session = AttendanceSession.objects.create(classroom=self.classroom)
        AttendanceRecord.objects.create(session=session, student=self.student, status='PRESENT')
        AttendanceRecord.objects.create(session=session, student=stranger, status='ABSENT')

        self.client.force_login(parent)
        response = self.client.get(reverse('accounts:dashboard'))
        self.assertContains(response, 'Kid One')
        self.assertNotContains(response, 'Not Mine')
        self.assertEqual(response.context['children_cards'][0]['overall']['rate'], 100.0)

    def test_parent_without_children_sees_helpful_empty_state(self):
        parent = User.objects.create_user('parent', password='test-password-123', role='PARENT')
        self.client.force_login(parent)
        self.assertContains(self.client.get(reverse('accounts:dashboard')), 'No students linked')

    def test_error_pages_render_with_site_chrome(self):
        self.client.force_login(self.admin)
        response = self.client.get('/definitely/not/here/')
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, 'Page not found', status_code=404)
