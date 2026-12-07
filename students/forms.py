# students/forms.py

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password

from .models import ClassRoom, Student, Teacher

User = get_user_model()

MAX_PHOTO_BYTES = 5 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {'image/jpeg', 'image/png', 'image/webp'}


def validate_face_photo(upload):
    """Shared validation for uploaded face photos."""
    if upload.size > MAX_PHOTO_BYTES:
        raise forms.ValidationError('Photo is too large (max 5 MB).')
    content_type = getattr(upload, 'content_type', None)
    if content_type and content_type not in ALLOWED_IMAGE_TYPES:
        raise forms.ValidationError('Upload a JPEG, PNG or WebP image.')
    return upload


class TeacherForm(forms.ModelForm):
    """
    Form to add/edit teachers.
    The related User is created/updated in the view; this form validates its fields.
    """
    first_name = forms.CharField(max_length=100, required=True, label='First Name')
    last_name = forms.CharField(max_length=100, required=False, label='Last Name')
    email = forms.EmailField(required=True)
    username = forms.CharField(max_length=150, required=True)

    class Meta:
        model = Teacher
        fields = ['employee_id', 'department', 'phone', 'qualification']
        widgets = {
            'employee_id': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'E.g., EMP001'}),
            'department': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'E.g., Computer Science'}),
            'phone': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '+91 XXXXXXXXXX'}),
            'qualification': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'E.g., B.Tech, M.Tech'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('first_name', 'last_name', 'email', 'username'):
            self.fields[name].widget.attrs.setdefault('class', 'form-control')
        if self.instance and self.instance.pk and self.instance.user_id:
            user = self.instance.user
            self.fields['first_name'].initial = user.first_name
            self.fields['last_name'].initial = user.last_name
            self.fields['email'].initial = user.email
            self.fields['username'].initial = user.username

    def _current_user_pk(self):
        return self.instance.user_id if self.instance and self.instance.pk else None

    def clean_username(self):
        username = self.cleaned_data['username'].strip()
        clash = User.objects.filter(username__iexact=username).exclude(pk=self._current_user_pk())
        if clash.exists():
            raise forms.ValidationError('Username already exists.')
        return username

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        clash = User.objects.filter(email__iexact=email).exclude(pk=self._current_user_pk())
        if clash.exists():
            raise forms.ValidationError('Email already registered.')
        return email


class StudentForm(forms.ModelForm):
    """Form to add/edit students."""

    parents = forms.ModelMultipleChoiceField(
        queryset=User.objects.none(),
        required=False,
        label='Parent accounts',
        widget=forms.SelectMultiple(attrs={'class': 'form-control', 'size': 5}),
        help_text='Hold Ctrl/Cmd to select several. Parents only see their own children.',
    )

    class Meta:
        model = Student
        fields = ['roll_no', 'name', 'classroom', 'photo', 'parents']
        widgets = {
            'roll_no': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'E.g., 001'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Student name'}),
            'classroom': forms.Select(attrs={'class': 'form-control'}),
            'photo': forms.FileInput(attrs={'class': 'form-control', 'accept': 'image/*', 'data-preview': '#photo-preview'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['parents'].queryset = User.objects.filter(role='PARENT').order_by('username')
        self.fields['parents'].label_from_instance = (
            lambda u: f'{u.get_full_name() or u.username} ({u.username})'
        )

    def clean_roll_no(self):
        roll_no = (self.cleaned_data.get('roll_no') or '').strip()
        if not roll_no:
            raise forms.ValidationError('Roll number is required.')
        if not roll_no.isalnum():
            raise forms.ValidationError('Roll number must contain only letters and numbers.')
        return roll_no

    def clean_photo(self):
        photo = self.cleaned_data.get('photo')
        if photo and hasattr(photo, 'size'):
            validate_face_photo(photo)
        return photo


class ClassRoomForm(forms.ModelForm):
    """Form to add/edit classrooms."""

    class Meta:
        model = ClassRoom
        fields = ['name']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'E.g., CSE-1'}),
        }

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        clash = ClassRoom.objects.filter(name__iexact=name).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError('A classroom with this name already exists.')
        return name


class TeacherPasswordChangeForm(forms.Form):
    new_password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}))
    confirm_password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}))

    def clean_new_password(self):
        password = self.cleaned_data.get('new_password')
        validate_password(password)  # runs all validators from settings
        return password

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('new_password') != cleaned.get('confirm_password'):
            raise forms.ValidationError('Passwords do not match.')
        return cleaned
