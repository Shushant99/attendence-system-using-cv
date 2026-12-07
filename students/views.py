import logging
import secrets

from django.contrib import messages
from django.contrib.auth import get_user_model, login as auth_login
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required, classrooms_for_user, students_for_user
from attendance.face_utils import count_samples, delete_embeddings, encoding_path
from attendance.models import AttendanceRecord
from attendance.services import summarize

from .encoding_utils import add_extra_samples, create_encodings_for_student
from .importer import ImportFileError, TEMPLATE_HEADERS, import_students, read_rows
from .forms import ClassRoomForm, StudentForm, TeacherForm, TeacherPasswordChangeForm, validate_face_photo
from .models import ClassRoom, Student, Teacher

User = get_user_model()
logger = logging.getLogger(__name__)

PAGE_SIZE = 20


def _generate_student_embedding(request, student):
    try:
        generated = create_encodings_for_student(student)
    except OSError:
        logger.exception('Could not delete source photo for student %s', student.pk)
        messages.error(
            request,
            'The face embedding was generated, but the registered photo could not be deleted.',
        )
        return

    if generated:
        messages.success(request, 'Face embedding generated and registered photo deleted.')
    else:
        messages.warning(
            request,
            'No clear face was found in that photo, so no face data was saved. '
            'Upload a well-lit, front-facing photo (the photo was kept so you can retry).',
        )


# ---------------------------------------------------------------------------
# Impersonation
# ---------------------------------------------------------------------------
@admin_required
@require_POST
def teacher_impersonate(request, pk):
    teacher = get_object_or_404(Teacher.objects.select_related('user'), pk=pk)
    admin_id = request.user.pk
    # login() flushes the session when the user changes, so the marker must be set *after* it.
    auth_login(request, teacher.user, backend='django.contrib.auth.backends.ModelBackend')
    request.session['impersonator_id'] = admin_id
    messages.warning(request, f'You are now impersonating {teacher.user.get_full_name() or teacher.user.username}.')
    return redirect('accounts:dashboard')


@login_required
@require_POST
def impersonate_stop(request):
    impersonator_id = request.session.get('impersonator_id')
    if not impersonator_id:
        return redirect('accounts:dashboard')
    admin_user = get_object_or_404(User, pk=impersonator_id)
    if not admin_user.is_admin():
        raise Http404
    auth_login(request, admin_user, backend='django.contrib.auth.backends.ModelBackend')
    messages.success(request, 'Returned to your admin account.')
    return redirect('students:teacher_list')


# ---------------------------------------------------------------------------
# Classrooms
# ---------------------------------------------------------------------------
@login_required
def classroom_list(request):
    if request.user.is_parent():
        return redirect('accounts:dashboard')
    classrooms = classrooms_for_user(request.user).annotate(student_total=Count('students', distinct=True))
    return render(request, 'students/classroom_list.html', {'classrooms': classrooms})


@admin_required
def classroom_create(request):
    form = ClassRoomForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Classroom created successfully!')
        return redirect('students:classroom_list')
    return render(request, 'students/classroom_form.html', {'form': form, 'title': 'Add Classroom'})


@admin_required
def classroom_update(request, pk):
    classroom = get_object_or_404(ClassRoom, pk=pk)
    form = ClassRoomForm(request.POST or None, instance=classroom)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Classroom updated successfully!')
        return redirect('students:classroom_list')
    return render(request, 'students/classroom_form.html', {'form': form, 'title': 'Edit Classroom'})


@admin_required
def classroom_delete(request, pk):
    classroom = get_object_or_404(ClassRoom, pk=pk)
    if request.method == 'POST':
        classroom.delete()
        messages.success(request, 'Classroom deleted successfully!')
        return redirect('students:classroom_list')
    return render(request, 'students/classroom_confirm_delete.html', {'classroom': classroom})


# ---------------------------------------------------------------------------
# Students
# ---------------------------------------------------------------------------
@login_required
def student_list(request):
    if request.user.is_parent():
        return redirect('accounts:dashboard')

    students = students_for_user(request.user).select_related('classroom')

    query = request.GET.get('q', '').strip()
    if query:
        students = students.filter(Q(name__icontains=query) | Q(roll_no__icontains=query))

    classroom_id = request.GET.get('classroom', '')
    if classroom_id.isdigit():
        students = students.filter(classroom_id=int(classroom_id))

    page = Paginator(students, PAGE_SIZE).get_page(request.GET.get('page'))
    for student in page:
        student.face_ready = encoding_path(student.pk).exists()

    querystring = request.GET.copy()
    querystring.pop('page', None)
    return render(request, 'students/student_list.html', {
        'page': page,
        'students': page,
        'query': query,
        'classroom_id': int(classroom_id) if classroom_id.isdigit() else None,
        'classrooms': classrooms_for_user(request.user),
        'querystring': querystring.urlencode(),
    })


@login_required
def student_detail(request, pk):
    student = get_object_or_404(students_for_user(request.user).select_related('classroom'), pk=pk)
    records = AttendanceRecord.objects.filter(student=student).select_related('session')
    return render(request, 'students/student_detail.html', {
        'student': student,
        'summary': summarize(records),
        'recent_records': records.order_by('-session__date')[:20],
        'sample_count': count_samples(student.pk),
        'parents': student.parents.all(),
        'can_manage': request.user.is_admin(),
    })


@admin_required
def student_create(request):
    form = StudentForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        student = form.save()
        if student.photo:
            _generate_student_embedding(request, student)
        messages.success(request, 'Student added successfully!')
        return redirect('students:student_detail', pk=student.pk)
    return render(request, 'students/student_form.html', {'form': form, 'title': 'Add Student'})


@admin_required
def student_update(request, pk):
    student = get_object_or_404(Student, pk=pk)
    form = StudentForm(request.POST or None, request.FILES or None, instance=student)
    if request.method == 'POST' and form.is_valid():
        student = form.save()
        if 'photo' in form.changed_data and student.photo:
            _generate_student_embedding(request, student)
        messages.success(request, 'Student updated successfully!')
        return redirect('students:student_detail', pk=student.pk)
    return render(request, 'students/student_form.html', {'form': form, 'title': 'Edit Student', 'student': student})


@admin_required
def student_delete(request, pk):
    student = get_object_or_404(Student, pk=pk)
    if request.method == 'POST':
        student.delete()
        messages.success(request, 'Student deleted successfully (face data removed too).')
        return redirect('students:student_list')
    return render(request, 'students/student_confirm_delete.html', {'student': student})


@admin_required
@require_POST
def student_add_samples(request, pk):
    """Upload extra photos (different angles/lighting) to improve recognition accuracy."""
    student = get_object_or_404(Student, pk=pk)
    files = request.FILES.getlist('images')
    if not files:
        messages.error(request, 'Choose at least one photo.')
        return redirect('students:student_detail', pk=pk)

    valid = []
    for upload in files[:10]:
        try:
            valid.append(validate_face_photo(upload))
        except Exception as exc:
            messages.error(request, f'{upload.name}: {getattr(exc, "messages", [exc])[0]}')

    if valid:
        added, failed = add_extra_samples(student, valid)
        if added:
            messages.success(request, f'{added} face sample(s) added. Photos were deleted after processing.')
        if failed:
            messages.warning(request, f'{failed} photo(s) had no detectable face and were skipped.')
    return redirect('students:student_detail', pk=pk)


@admin_required
@require_POST
def student_reset_face(request, pk):
    student = get_object_or_404(Student, pk=pk)
    delete_embeddings(student.pk)
    messages.success(request, f'Face data for {student.name} was removed. Re-enroll with new photos.')
    return redirect('students:student_detail', pk=pk)


@admin_required
def student_import(request):
    """Upload a CSV/XLSX of students. Face photos are added afterwards (they cannot come from a spreadsheet)."""
    result = None
    if request.method == 'POST':
        upload = request.FILES.get('file')
        if not upload:
            messages.error(request, 'Choose a .csv or .xlsx file.')
        else:
            try:
                result = import_students(
                    read_rows(upload),
                    create_classrooms='create_classrooms' in request.POST,
                    update_existing='update_existing' in request.POST,
                    skip_invalid='skip_invalid' in request.POST,
                    dry_run='dry_run' in request.POST,
                )
            except ImportFileError as exc:
                messages.error(request, str(exc))
            else:
                if result.dry_run:
                    messages.info(request, 'Dry run only - nothing was saved.')
                elif result.created or result.updated:
                    messages.success(request, f'Imported: {result.created} added, {result.updated} updated.')
    return render(request, 'students/student_import.html', {'result': result})


@admin_required
def student_import_template(request):
    import csv
    from django.http import HttpResponse

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="students_template.csv"'
    writer = csv.writer(response)
    writer.writerow(TEMPLATE_HEADERS)
    writer.writerow(['101', 'Asha Verma', 'CSE-1', ''])
    writer.writerow(['102', 'Ravi Kumar', 'CSE-1', 'parent_username_optional'])
    return response


# ---------------------------------------------------------------------------
# Teachers
# ---------------------------------------------------------------------------
@admin_required
def teacher_list(request):
    teachers = Teacher.objects.select_related('user').prefetch_related('assigned_classrooms')
    return render(request, 'students/teacher_list.html', {'teachers': teachers})


@admin_required
def teacher_create(request):
    form = TeacherForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        temp_password = secrets.token_urlsafe(12)
        with transaction.atomic():
            user = User.objects.create_user(
                username=form.cleaned_data['username'],
                email=form.cleaned_data['email'],
                password=temp_password,
                first_name=form.cleaned_data['first_name'],
                last_name=form.cleaned_data['last_name'],
                role='TEACHER',
            )
            teacher = form.save(commit=False)
            teacher.user = user
            teacher.save()
        messages.success(
            request,
            f'Teacher created. Temporary password (shown once): {temp_password}',
        )
        return redirect('students:teacher_assign_classrooms', pk=teacher.pk)
    return render(request, 'students/teacher_form.html', {'form': form, 'title': 'Add New Teacher'})


@admin_required
def teacher_update(request, pk):
    teacher = get_object_or_404(Teacher.objects.select_related('user'), pk=pk)
    form = TeacherForm(request.POST or None, instance=teacher)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            user = teacher.user
            user.first_name = form.cleaned_data['first_name']
            user.last_name = form.cleaned_data['last_name']
            user.email = form.cleaned_data['email']
            user.username = form.cleaned_data['username']
            user.save()
            form.save()
        messages.success(request, 'Teacher updated successfully!')
        return redirect('students:teacher_list')
    return render(request, 'students/teacher_form.html', {'form': form, 'title': 'Edit Teacher'})


@admin_required
def teacher_delete(request, pk):
    teacher = get_object_or_404(Teacher.objects.select_related('user'), pk=pk)
    if request.method == 'POST':
        teacher.user.delete()  # cascades to the Teacher profile
        messages.success(request, 'Teacher deleted successfully!')
        return redirect('students:teacher_list')
    return render(request, 'students/teacher_confirm_delete.html', {'teacher': teacher})


@admin_required
def teacher_assign_classrooms(request, pk):
    """Admin can assign/update classrooms for a teacher."""
    teacher = get_object_or_404(Teacher.objects.select_related('user'), pk=pk)
    if request.method == 'POST':
        valid_ids = ClassRoom.objects.filter(pk__in=request.POST.getlist('classrooms')).values_list('pk', flat=True)
        teacher.assigned_classrooms.set(valid_ids)
        messages.success(request, f'Classrooms updated for {teacher.user.get_full_name() or teacher.user.username}')
        return redirect('students:teacher_list')

    return render(request, 'students/teacher_assign_classrooms.html', {
        'teacher': teacher,
        'all_classrooms': ClassRoom.objects.all(),
        'assigned_ids': list(teacher.assigned_classrooms.values_list('id', flat=True)),
    })


@admin_required
def teacher_change_password(request, pk):
    teacher = get_object_or_404(Teacher.objects.select_related('user'), pk=pk)
    form = TeacherPasswordChangeForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        teacher.user.set_password(form.cleaned_data['new_password'])
        teacher.user.save()
        messages.success(request, f'Password updated for {teacher.user.get_full_name() or teacher.user.username}.')
        return redirect('students:teacher_list')
    return render(request, 'students/teacher_change_password.html', {'form': form, 'teacher': teacher})
