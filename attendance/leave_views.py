import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import parent_required, students_for_user, teacher_required

from .forms import LeaveRequestForm
from .models import LeaveRequest
from .notifications import notify_leave_decision
from .services import apply_leave

logger = logging.getLogger('attendance')


@parent_required
def leave_create(request):
    if not students_for_user(request.user).exists():
        messages.warning(request, 'No student is linked to your account yet. Ask the school administrator.')
        return redirect('accounts:dashboard')
    initial = {}
    if request.GET.get('student', '').isdigit():
        initial['student'] = int(request.GET['student'])
    form = LeaveRequestForm(request.user, request.POST or None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        leave = form.save(commit=False)
        leave.requested_by = request.user
        leave.save()
        messages.success(request, 'Leave request sent. You will be e-mailed when it is reviewed.')
        return redirect('attendance:leave_list')
    return render(request, 'attendance/leave_form.html', {'form': form})


@login_required
def leave_list(request):
    user = request.user
    if user.is_admin() or user.is_teacher():
        leaves = LeaveRequest.objects.filter(student__in=students_for_user(user))
        is_staff = True
    elif user.is_parent():
        leaves = LeaveRequest.objects.filter(student__in=students_for_user(user))
        is_staff = False
    else:
        return redirect('accounts:dashboard')

    status = request.GET.get('status', 'PENDING' if is_staff else '')
    if status in dict(LeaveRequest.STATUS_CHOICES):
        leaves = leaves.filter(status=status)
    else:
        status = ''
    return render(request, 'attendance/leave_list.html', {
        'leaves': leaves.select_related('student__classroom', 'requested_by', 'reviewed_by')[:200],
        'status': status,
        'status_choices': LeaveRequest.STATUS_CHOICES,
        'is_staff_view': is_staff,
    })


@teacher_required
@require_POST
def leave_review(request, leave_id):
    leave = get_object_or_404(
        LeaveRequest.objects.filter(student__in=students_for_user(request.user)).select_related('student'),
        pk=leave_id,
    )
    decision = request.POST.get('decision')
    if leave.status != 'PENDING':
        messages.warning(request, 'That request was already handled.')
        return redirect('attendance:leave_list')
    if decision not in ('APPROVED', 'REJECTED'):
        messages.error(request, 'Invalid decision.')
        return redirect('attendance:leave_list')

    with transaction.atomic():
        leave.status = decision
        leave.reviewed_by = request.user
        leave.reviewed_at = timezone.now()
        leave.review_note = request.POST.get('note', '').strip()[:300]
        leave.save()
        updated = apply_leave(leave, request.user) if decision == 'APPROVED' else 0
    notify_leave_decision(leave)
    logger.info('Leave %s %s by %s', leave.pk, decision, request.user.username)
    messages.success(
        request,
        f'Leave {decision.lower()}.' + (f' {updated} existing absence(s) changed to Leave.' if updated else ''),
    )
    return redirect('attendance:leave_list')


@parent_required
@require_POST
def leave_cancel(request, leave_id):
    leave = get_object_or_404(LeaveRequest, pk=leave_id, requested_by=request.user)
    if leave.status == 'PENDING':
        leave.status = 'CANCELLED'
        leave.save(update_fields=['status'])
        messages.success(request, 'Leave request cancelled.')
    else:
        messages.warning(request, 'Only pending requests can be cancelled.')
    return redirect('attendance:leave_list')
