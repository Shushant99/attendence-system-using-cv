# accounts/permissions.py
"""Role-based access control helpers: decorators, a CBV mixin and queryset scoping."""

from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect


def _deny(request):
    messages.error(request, 'You do not have permission to access this page.')
    return redirect('accounts:dashboard')


def admin_required(view_func):
    """Require an administrator (ADMIN role or superuser)."""
    @wraps(view_func)
    @login_required
    def wrapped_view(request, *args, **kwargs):
        if not request.user.is_admin():
            return _deny(request)
        return view_func(request, *args, **kwargs)
    return wrapped_view


def teacher_required(view_func):
    """Require a teacher or an administrator."""
    @wraps(view_func)
    @login_required
    def wrapped_view(request, *args, **kwargs):
        if not request.user.is_teacher() and not request.user.is_admin():
            return _deny(request)
        return view_func(request, *args, **kwargs)
    return wrapped_view


def parent_required(view_func):
    """Require a parent account."""
    @wraps(view_func)
    @login_required
    def wrapped_view(request, *args, **kwargs):
        if not request.user.is_parent():
            return _deny(request)
        return view_func(request, *args, **kwargs)
    return wrapped_view


def role_required(*roles):
    """Require one of the given roles (admins always pass)."""
    def decorator(view_func):
        @wraps(view_func)
        @login_required
        def wrapped_view(request, *args, **kwargs):
            if request.user.role not in roles and not request.user.is_admin():
                return _deny(request)
            return view_func(request, *args, **kwargs)
        return wrapped_view
    return decorator


class PermissionMixin:
    """Mixin to check user permissions in class-based views."""

    required_role = None

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        if self.required_role and not self._has_permission(request.user):
            return _deny(request)
        return super().dispatch(request, *args, **kwargs)

    def _has_permission(self, user):
        if isinstance(self.required_role, (list, tuple)):
            return user.role in self.required_role or user.is_admin()
        return user.role == self.required_role or user.is_admin()


# ---------------------------------------------------------------------------
# Permission predicates
# ---------------------------------------------------------------------------
def can_manage_attendance(user):
    return user.is_admin() or user.is_teacher()


def can_manage_students(user):
    return user.is_admin()


def can_view_reports(user):
    return user.is_admin() or user.is_teacher()


def can_view_analytics(user):
    return user.is_admin() or user.is_teacher()


# ---------------------------------------------------------------------------
# Queryset scoping - the single source of truth for "what may this user see?"
# ---------------------------------------------------------------------------
def classrooms_for_user(user):
    """Classrooms the user may work with: all for admins, assigned for teachers."""
    from students.models import ClassRoom

    if user.is_admin():
        return ClassRoom.objects.all()
    if user.is_teacher():
        return ClassRoom.objects.filter(teachers__user=user).distinct()
    return ClassRoom.objects.none()


def students_for_user(user):
    """Students the user may view: all, assigned classrooms, or own children."""
    from students.models import Student

    if user.is_admin():
        return Student.objects.all()
    if user.is_teacher():
        return Student.objects.filter(classroom__in=classrooms_for_user(user))
    if user.is_parent():
        return Student.objects.filter(parents=user)
    return Student.objects.none()


def sessions_for_user(user):
    """Attendance sessions the user may view (parents never see class sessions)."""
    from attendance.models import AttendanceSession

    if user.is_admin():
        return AttendanceSession.objects.all()
    if user.is_teacher():
        return AttendanceSession.objects.filter(classroom__in=classrooms_for_user(user))
    return AttendanceSession.objects.none()
