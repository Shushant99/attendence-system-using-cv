# smart_attendance/urls.py

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include(('accounts.urls', 'accounts'), namespace='accounts')),
    path('students/', include(('students.urls', 'students'), namespace='students')),
    path('attendance/', include(('attendance.urls', 'attendance'), namespace='attendance')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler403 = 'smart_attendance.views.permission_denied'
handler404 = 'smart_attendance.views.page_not_found'
handler500 = 'smart_attendance.views.server_error'
