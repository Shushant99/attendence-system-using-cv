# accounts/views.py

from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from attendance.models import AttendanceRecord, AttendanceSession, LeaveRequest
from attendance.services import low_attendance_students, start_date_for, summarize
from students.models import ClassRoom, Student, Teacher

from .forms import LoginForm, RegisterForm, StyledPasswordChangeForm
from .permissions import admin_required, classrooms_for_user, sessions_for_user, students_for_user

User = get_user_model()


@require_http_methods(['GET', 'POST'])
def register(request):
    if request.user.is_authenticated:
        return redirect('accounts:dashboard')

    form = RegisterForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Registration successful! Please login.')
        return redirect('accounts:login')
    return render(request, 'accounts/register.html', {'form': form})


@require_http_methods(['GET', 'POST'])
def login_view(request):
    if request.user.is_authenticated:
        return redirect('accounts:dashboard')

    if request.method == 'POST':
        form = LoginForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            messages.success(request, f'Welcome, {user.first_name or user.username}!')
            next_url = request.POST.get('next') or request.GET.get('next')
            if next_url and next_url.startswith('/') and not next_url.startswith('//'):
                return redirect(next_url)
            return redirect('accounts:dashboard')
    else:
        form = LoginForm()

    return render(request, 'accounts/login.html', {'form': form})


@require_POST
def logout_view(request):
    logout(request)
    messages.success(request, 'Logged out successfully!')
    return redirect('accounts:login')


@login_required
@require_http_methods(['GET', 'POST'])
def password_change(request):
    """Let any signed-in user change their own password (teachers get a temp one on creation)."""
    form = StyledPasswordChangeForm(request.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)  # keep the user signed in
        messages.success(request, 'Your password was updated.')
        return redirect('accounts:dashboard')
    return render(request, 'accounts/password_change.html', {'form': form})


# ---------------------------------------------------------------------------
# Dashboard (content depends on the role)
# ---------------------------------------------------------------------------
def _staff_context(user):
    today = timezone.localdate()
    classrooms = classrooms_for_user(user)
    sessions_today = {
        s.classroom_id: s
        for s in sessions_for_user(user).filter(date=today)
    }
    classroom_rows = [
        {
            'classroom': c,
            'student_total': c.student_total,
            'session': sessions_today.get(c.pk),
        }
        for c in classrooms.annotate(student_total=Count('students', distinct=True))
    ]

    week_records = AttendanceRecord.objects.filter(
        session__classroom__in=classrooms, session__date__gte=start_date_for(7)
    )
    ctx = {
        'classroom_rows': classroom_rows,
        'today_summary': summarize(
            AttendanceRecord.objects.filter(session__classroom__in=classrooms, session__date=today)
        ),
        'week_summary': summarize(week_records),
        'low_students': low_attendance_students(week_records)[:5],
        'recent_sessions': sessions_for_user(user).select_related('classroom')[:6],
        'sessions_today_count': len(sessions_today),
        'pending_leaves': LeaveRequest.objects.filter(status='PENDING', student__in=students_for_user(user)).count(),
    }
    if user.is_admin():
        ctx['totals'] = {
            'classrooms': ClassRoom.objects.count(),
            'students': Student.objects.count(),
            'teachers': Teacher.objects.count(),
            'users': User.objects.count(),
        }
    return ctx


def _parent_context(user):
    cards = []
    for child in user.children.select_related('classroom'):
        records = AttendanceRecord.objects.filter(student=child)
        month = records.filter(session__date__gte=start_date_for(30))
        cards.append({
            'student': child,
            'overall': summarize(records),
            'month': summarize(month),
            'recent': records.select_related('session').order_by('-session__date')[:5],
        })
    return {
        'children_cards': cards,
        'pending_leaves': LeaveRequest.objects.filter(status='PENDING', student__in=user.children.all()).count(),
    }


@login_required
def dashboard(request):
    user = request.user
    context = {}
    if user.is_admin() or user.is_teacher():
        context.update(_staff_context(user))
    elif user.is_parent():
        context.update(_parent_context(user))
    return render(request, 'dashboard.html', context)


# ---------------------------------------------------------------------------
# User & role management (admin only)
# ---------------------------------------------------------------------------
@admin_required
def user_list(request):
    users = User.objects.all().order_by('-date_joined')
    query = request.GET.get('q', '').strip()
    if query:
        users = users.filter(
            Q(username__icontains=query) | Q(email__icontains=query)
            | Q(first_name__icontains=query) | Q(last_name__icontains=query)
        )
    role = request.GET.get('role', '')
    if role in dict(User.ROLE_CHOICES):
        users = users.filter(role=role)
    return render(request, 'accounts/user_list.html', {
        'users': users, 'query': query, 'role': role, 'role_choices': User.ROLE_CHOICES,
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def user_role_update(request, user_id):
    target = get_object_or_404(User, id=user_id)

    if target == request.user:
        messages.error(request, 'You cannot change your own role.')
        return redirect('accounts:user_list')

    if request.method == 'POST':
        new_role = request.POST.get('role')
        if new_role not in dict(User.ROLE_CHOICES):
            messages.error(request, 'Invalid role selected.')
            return redirect('accounts:user_list')

        old_role = target.role
        target.role = new_role
        target.save(update_fields=['role'])
        messages.success(request, f'{target.username} role changed from {old_role} to {new_role}')
        return redirect('accounts:user_list')

    # NB: context key is "target_user" - "user" would shadow the signed-in user in templates.
    return render(request, 'accounts/user_role_update.html', {
        'target_user': target,
        'role_choices': User.ROLE_CHOICES,
    })


@admin_required
@require_POST
def user_delete(request, user_id):
    target = get_object_or_404(User, id=user_id)

    if target == request.user:
        messages.error(request, 'You cannot delete your own account.')
        return redirect('accounts:user_list')

    username = target.username
    target.delete()
    messages.success(request, f'User {username} has been deleted.')
    return redirect('accounts:user_list')
