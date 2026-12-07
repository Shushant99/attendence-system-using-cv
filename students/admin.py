from django.contrib import admin

from .models import ClassRoom, Student, StudentImage, Teacher


@admin.register(ClassRoom)
class ClassRoomAdmin(admin.ModelAdmin):
    search_fields = ('name',)


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ('roll_no', 'name', 'classroom')
    list_filter = ('classroom',)
    search_fields = ('roll_no', 'name')
    filter_horizontal = ('parents',)


@admin.register(Teacher)
class TeacherAdmin(admin.ModelAdmin):
    list_display = ('user', 'employee_id', 'department')
    search_fields = ('employee_id', 'user__username', 'user__first_name')
    filter_horizontal = ('assigned_classrooms',)


admin.site.register(StudentImage)
