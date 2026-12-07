# attendance/urls.py

from django.urls import path

from . import leave_views, views

app_name = 'attendance'

urlpatterns = [
    # Session lifecycle
    path('classrooms/<int:classroom_id>/start/', views.start_attendance, name='start_session'),
    path('sessions/<int:session_id>/take/', views.take_attendance, name='take_attendance'),
    path('sessions/<int:session_id>/process-frame/', views.process_frame, name='process_frame'),
    path('sessions/<int:session_id>/status/', views.session_status, name='session_status'),
    path('sessions/<int:session_id>/end/', views.end_attendance, name='end_attendance'),
    path('sessions/<int:session_id>/reopen/', views.reopen_attendance, name='reopen_attendance'),
    path('sessions/<int:session_id>/bulk/', views.bulk_update_status, name='bulk_update_status'),
    path('sessions/<int:session_id>/', views.attendance_detail, name='attendance_detail'),
    path('records/<int:record_id>/update/', views.update_record_status, name='update_record_status'),

    # Reports
    path('reports/', views.session_report_list, name='session_report_list'),
    path('reports/<int:session_id>/', views.session_report_detail, name='session_report_detail'),

    # Leave requests
    path('leave/', leave_views.leave_list, name='leave_list'),
    path('leave/new/', leave_views.leave_create, name='leave_create'),
    path('leave/<int:leave_id>/review/', leave_views.leave_review, name='leave_review'),
    path('leave/<int:leave_id>/cancel/', leave_views.leave_cancel, name='leave_cancel'),

    # Analytics & export
    path('analytics/', views.attendance_analytics, name='analytics'),
    path('api/analytics-data/', views.analytics_api_data, name='analytics_api_data'),
    path('export/csv/', views.export_attendance_csv, name='export_csv'),
    path('export/session/<int:session_id>/csv/', views.export_session_csv, name='export_session_csv'),
    path('export/student/<int:student_id>/csv/', views.export_student_csv, name='export_student_csv'),
]
