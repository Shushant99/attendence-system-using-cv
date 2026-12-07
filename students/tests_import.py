import io

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from students.importer import ImportFileError, import_students, read_rows
from students.models import ClassRoom, Student

User = get_user_model()
PW = 'test-password-123'


def csv_upload(text, name='students.csv'):
    return SimpleUploadedFile(name, text.encode('utf-8-sig'), content_type='text/csv')


class ImporterTests(TestCase):
    def setUp(self):
        self.c1 = ClassRoom.objects.create(name='CSE-1')
        self.parent = User.objects.create_user('mum', 'mum@x.com', PW, role='PARENT')

    def test_happy_path_creates_students_classrooms_and_links_parents(self):
        rows = read_rows(csv_upload('Roll No,Name,Class,Parent\n101,Asha,CSE-1,mum\n102,Ravi,ECE-1,MUM@x.com\n'))
        result = import_students(rows, create_classrooms=True)
        self.assertTrue(result.ok)
        self.assertEqual((result.created, result.classrooms_created), (2, 1))
        self.assertEqual(Student.objects.get(roll_no='102').classroom.name, 'ECE-1')
        self.assertEqual(list(Student.objects.get(roll_no='101').parents.all()), [self.parent])

    def test_any_error_saves_nothing_unless_skip_invalid(self):
        rows = read_rows(csv_upload('roll_no,name,classroom\n101,Asha,CSE-1\n1 2,Bad,CSE-1\n103,,CSE-1\n104,Dup,NOPE\n'))
        result = import_students(rows)
        self.assertEqual([line for line, _ in result.errors], [3, 4, 5])
        self.assertEqual(Student.objects.count(), 0)
        result = import_students(rows, skip_invalid=True)
        self.assertEqual(result.created, 1)
        self.assertEqual(Student.objects.count(), 1)

    def test_duplicates_existing_and_update_mode(self):
        Student.objects.create(roll_no='101', name='Old', classroom=self.c1)
        rows = read_rows(csv_upload('roll_no,name,classroom\n101,New,CSE-1\n105,A,CSE-1\n105,B,CSE-1\n'))
        result = import_students(rows)
        self.assertEqual(result.skipped, 1)
        self.assertEqual(len(result.errors), 1)                       # in-file duplicate 105
        self.assertEqual(Student.objects.get(roll_no='101').name, 'Old')
        result = import_students(rows, update_existing=True, skip_invalid=True)
        self.assertEqual(Student.objects.get(roll_no='101').name, 'New')

    def test_dry_run_saves_nothing(self):
        rows = read_rows(csv_upload('roll_no,name,classroom\n101,Asha,CSE-1\n'))
        result = import_students(rows, dry_run=True)
        self.assertEqual(result.created, 1)
        self.assertEqual(Student.objects.count(), 0)

    def test_unknown_parent_is_a_row_error(self):
        rows = read_rows(csv_upload('roll_no,name,classroom,parent_username\n101,Asha,CSE-1,ghost\n'))
        self.assertIn('ghost', import_students(rows).errors[0][1])

    def test_xlsx_with_numeric_roll_numbers(self):
        from openpyxl import Workbook
        wb = Workbook(); ws = wb.active
        ws.append(['roll_no', 'name', 'classroom']); ws.append([101, 'Asha', 'CSE-1'])
        buf = io.BytesIO(); wb.save(buf)
        rows = read_rows(SimpleUploadedFile('s.xlsx', buf.getvalue()))
        self.assertEqual(rows[0]['roll_no'], '101')                    # not "101.0"
        self.assertTrue(import_students(rows).ok)

    def test_bad_files_are_rejected_cleanly(self):
        for upload in (SimpleUploadedFile('a.txt', b'x'), csv_upload(''), csv_upload('foo,bar\n1,2\n')):
            with self.assertRaises(ImportFileError):
                read_rows(upload)


class ImportViewTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin', 'a@x.com', PW, role='ADMIN')
        self.teacher = User.objects.create_user('teach', 't@x.com', PW, role='TEACHER')

    def test_admin_can_import_and_download_template(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse('students:student_import'), {
            'file': csv_upload('roll_no,name,classroom\n101,Asha,CSE-1\n'), 'create_classrooms': 'on'})
        self.assertContains(response, 'added')
        self.assertTrue(Student.objects.filter(roll_no='101').exists())
        template = self.client.get(reverse('students:student_import_template'))
        self.assertIn('roll_no,name,classroom,parent_username', template.content.decode())

    def test_teacher_cannot_import(self):
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse('students:student_import')).status_code, 302)
        self.client.post(reverse('students:student_import'), {'file': csv_upload('roll_no,name,classroom\n1,A,B\n')})
        self.assertFalse(Student.objects.exists())
