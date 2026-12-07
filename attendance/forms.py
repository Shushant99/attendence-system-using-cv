from datetime import timedelta

from django import forms
from django.utils import timezone

from accounts.permissions import students_for_user

from .models import LeaveRequest

MAX_LEAVE_DAYS = 60


class LeaveRequestForm(forms.ModelForm):
    class Meta:
        model = LeaveRequest
        fields = ['student', 'start_date', 'end_date', 'reason']
        widgets = {
            'student': forms.Select(attrs={'class': 'form-control'}),
            'start_date': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'end_date': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'reason': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'maxlength': 500,
                                            'placeholder': 'E.g. fever, family function…'}),
        }

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields['student'].queryset = students_for_user(user).select_related('classroom')
        self.fields['student'].empty_label = None
        today = timezone.localdate()
        self.fields['start_date'].initial = today
        self.fields['end_date'].initial = today

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get('start_date'), cleaned.get('end_date')
        if start and end:
            if end < start:
                self.add_error('end_date', 'End date cannot be before the start date.')
            elif (end - start).days + 1 > MAX_LEAVE_DAYS:
                self.add_error('end_date', f'Leave cannot be longer than {MAX_LEAVE_DAYS} days.')
            elif start < timezone.localdate() - timedelta(days=7):
                self.add_error('start_date', 'Leave can only be requested up to 7 days in the past.')
            student = cleaned.get('student')
            if student and LeaveRequest.objects.filter(
                student=student, status__in=['PENDING', 'APPROVED'], start_date__lte=end, end_date__gte=start,
            ).exists():
                raise forms.ValidationError('There is already a pending or approved leave request for those dates.')
        return cleaned
