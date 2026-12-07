# Smart Attendance System (Django + Face Recognition)

A web-based attendance system that uses real-time webcam-based face recognition to automatically mark students as present. Features include teacher and admin dashboards for manual attendance management, comprehensive reporting, and automated absence tracking.

## 🚀 Features

- **Face recognition attendance**: live browser camera → DeepFace (Facenet) matching; boxes drawn client-side
- **Multi-sample enrollment**: add several photos per student (different angles/light) for better accuracy
- **Photo privacy**: photos are deleted right after the face embedding is stored; deleting a student deletes their face data
- **Four roles**: Admin, Teacher (own classrooms only), Parent (own children only, read-only)
- **Manual control**: edit any status (Present / Absent / Late / Leave), bulk "all present/absent", reopen a session
- **Audit trail**: every status change (face, manual, bulk) is stored with who/when
- **Reports & analytics**: filterable session list, per-session reports, charts, low-attendance alerts
- **CSV export**: all data, one session, or one student (spreadsheet-formula safe)
- **Leave requests**: parents request leave online; teachers approve/reject; approved leave becomes "Leave" automatically
- **E-mail alerts**: parents are e-mailed when their child is marked absent (sent once, retried on failure)
- **Import / export**: bulk-import students from CSV/Excel; export any report as Excel, PDF or CSV
- **Anti-spoofing (optional)**: rejects printed photos / phone screens held up to the camera
- **Dark mode**: toggle in the navbar, follows your OS setting by default
- **Admin tools**: user/role management, teacher accounts, classroom assignment, impersonation, self-service password change

## 📋 Prerequisites

- **Python**: 3.10+ (3.12 recommended)
- **Webcam**: For face recognition
- **Database**: SQLite (configured by default)
- **OS Support**: Windows, macOS, Linux

## 🔧 Installation & Setup

### 1. Clone Repository

```bash
git clone <repository-url>
cd attendence-system-using-cv
```

### 2. Create Virtual Environment

```bash
# Windows
python -m venv venv
venv\Scripts\activate

# macOS/Linux
python3 -m venv venv
source venv/bin/activate
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt        # full app incl. DeepFace (runs on ONNX Runtime - no TensorFlow needed)
# or, to only develop/run the tests without face recognition:
pip install -r requirements-dev.txt
```

### 4. Environment Configuration (Required)

Copy `.env.example` to `.env` in the project root. Generate a Django secret key with:

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Put the generated key and local development settings in `.env`:

```env
DJANGO_SECRET_KEY=paste-the-generated-key-here
DJANGO_DEBUG=True
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1
DJANGO_CSRF_TRUSTED_ORIGINS=http://localhost:8000
```

`DJANGO_DEBUG=True` is for local development only. Keep `.env` private; it is ignored by Git.

### 5. Database Setup

Apply the migrations included in the repository:

```bash
python manage.py migrate
```

Create a superuser (admin account):

```bash
python manage.py createsuperuser
```

### 6. Run Development Server

```bash
python manage.py runserver
```

The application will be available at `http://127.0.0.1:8000/`

## 📁 Project Structure

```
attendence-system-using-cv/
├── smart_attendance/          # Main project configuration
│   ├── settings.py           # Django settings
│   ├── urls.py               # URL routing
│   ├── logging_config.py      # Logging configuration
│   └── wsgi.py               # WSGI entry point
├── accounts/                  # User authentication app
│   ├── models.py             # User model
│   ├── views.py              # Authentication views
│   ├── forms.py              # Registration/Login forms
│   └── urls.py               # Account URLs
├── students/                  # Student management app
│   ├── models.py             # Student, Classroom, Teacher models
│   ├── views.py              # CRUD views for students/classrooms
│   ├── forms.py              # Student/Classroom forms
│   ├── encoding_utils.py      # Face encoding utilities
│   └── urls.py               # Student URLs
├── attendance/               # Attendance tracking app
│   ├── models.py             # AttendanceSession, AttendanceRecord models
│   ├── views.py              # Attendance views
│   ├── face_utils.py         # Face recognition utilities
│   ├── urls.py               # Attendance URLs
│   └── templatetags/         # Custom template filters
├── templates/                # HTML templates
│   ├── base.html             # Base template
│   ├── dashboard.html        # Dashboard
│   ├── navbar.html           # Navigation
│   ├── accounts/             # Auth templates
│   ├── students/             # Student management templates
│   └── attendance/           # Attendance templates
├── static/                   # Static files (CSS, JS)
│   ├── css/styles.css        # Styling
│   └── js/attendance.js      # JavaScript functions
├── media/                    # User-uploaded files (photos, encodings)
├── logs/                     # Application logs
├── db.sqlite3                # SQLite database
├── manage.py                 # Django management script
├── requirements.txt          # Python dependencies
└── README.md                 # This file
```

## 🏃 Usage Guide

### Admin
1. Create classrooms, then add students (photo optional but needed for recognition).
2. On a student's page, upload extra photos (3–5 is ideal) and link parent accounts.
3. Add teachers (a one-time temporary password is shown) and assign classrooms.
4. Parents register themselves; set their role under **User Management → Parent**, then link them to a student.

### Teacher
1. Dashboard → **Take attendance** for an assigned classroom.
2. Allow camera access (HTTPS or `localhost` required by browsers). Recognised students turn present automatically.
3. Fix anything manually (status dropdown saves instantly), then **End session**. Unmarked students are recorded Absent.
4. Sessions can be reopened the same day.

### Parent
Sign in to see each linked child's attendance rate, recent days, and download their history as CSV.

## 🗄️ Database Models

### Student

- `roll_no`: Student roll number (unique)
- `name`: Student name
- `classroom`: Foreign key to ClassRoom
- `photo`: Temporary student photo used to generate the face embedding; deleted after successful generation

### Classroom

- `name`: Classroom name (unique)
- `created_at`: Creation timestamp

### AttendanceSession

- `classroom`: Foreign key to ClassRoom
- `date`: Session date
- `start_time`: Session start time
- `end_time`: Session end time
- `taken_by`: Teacher who started session

### AttendanceRecord

- `session`: Foreign key to AttendanceSession
- `student`: Foreign key to Student
- `status`: Present/Absent/Late/Leave
- `timestamp`: When record was created
- `marked_by`: User who manually marked (empty = automatic)
- `match_distance`: face-match distance for automatic marks

### AttendanceChange

- Audit row per status change: old/new status, source (FACE/MANUAL/BULK/SYSTEM), user, time

### Student (additional)

- `parents`: parent accounts allowed to view this student

### Teacher

- `user`: OneToOne relationship with User
- `employee_id`: Unique employee ID
- `department`: Department
- `phone`: Contact number
- `qualification`: Academic qualification

## ⚙️ Configuration

### Face Recognition Settings

Set in `.env` (see `.env.example`): `FACE_MODEL_NAME`, `FACE_DIST_THRESHOLD`, `FACE_MAX_SAMPLES_PER_STUDENT`, `LOW_ATTENDANCE_THRESHOLD`.
`FACE_DIST_THRESHOLD` is a cosine *distance*: lower is stricter. The default 0.65 favours recall; if you see wrong students
being marked present, lower it (DeepFace's published value for Facenet is about 0.40).

### Logging

Logs are stored in the `logs/` directory:

- `debug.log`: Detailed debug information
- `attendance.log`: Attendance-related events
- `face_recognition.log`: Face recognition details

## 📊 Features in Detail

### Face Recognition Pipeline

1. **Capture**: Webcam captures live video frames
2. **Detection**: Haar Cascade finds faces (server side)
3. **Embedding**: DeepFace generates a Facenet embedding per face
4. **Matching**: cosine distance against the *classroom's* enrolled samples only
5. **Mark**: Absent → Present automatically (manual Late/Leave is never overwritten) and logged

### Manual Adjustments

Teachers can manually change attendance status:

- Present → Absent
- Absent → Present/Leave/Late
- Every change is stored in the audit trail (shown on the session page)

## ✉️ E-mail alerts, leave requests, import & anti-spoofing

**E-mail alerts.** When a session is ended, parents of absent students are e-mailed (once per absence). By default e-mails are
printed to the server console so nothing is sent by accident. To send real e-mail set `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`
plus `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` and `SITE_URL` (used for links) in `.env`.
Turn alerts off with `ABSENCE_ALERTS_ENABLED=False`. SMS is not included (it needs a provider such as Twilio).

**Leave requests.** Parents use *Leave → New request*; teachers/admins review under *Leave*. Approving converts any existing
Absent records in those dates to Leave, and future sessions start those students as Leave (no absence e-mail). Parents are e-mailed the decision.

**Bulk import.** *Students → Import* accepts `.csv` / `.xlsx` with columns `roll_no, name, classroom[, parent_username]`
(download the template there). Use *Dry run* first. Photos cannot come from a spreadsheet - add them per student afterwards.

**Exports.** Every export menu offers Excel, PDF and CSV (`?format=xlsx|pdf|csv`). Cells that look like formulas are neutralised.

**Anti-spoofing.** Set `FACE_ANTI_SPOOFING=True` and `pip install -r requirements-antispoof.txt` (adds PyTorch). Faces judged to be a
photo/screen are drawn orange and never marked present. This is a *passive* check - it raises the bar but is not a guarantee;
test it with your own cameras and lighting.

## 🔍 Troubleshooting

### Camera Not Working

- Check camera permissions
- Ensure camera is not in use by other applications
- Restart the development server

### Low Recognition Accuracy

- Ensure good lighting conditions
- Use clear, frontal photos during student registration
- Adjust `DIST_THRESHOLD` in face_utils.py

### Database Errors

```bash
# Reset database (WARNING: Deletes all data)
rm db.sqlite3
python manage.py migrate
python manage.py createsuperuser
```

### Missing Dependencies

```bash
# Install or restore project dependencies
python -m pip install -r requirements.txt
```

## 🚀 Deployment

### Production Setup

1. Set `DJANGO_DEBUG=False` in the deployment environment.
2. Set `DJANGO_SECRET_KEY` to a unique, securely generated value.
3. Set `DJANGO_ALLOWED_HOSTS` and `DJANGO_CSRF_TRUSTED_ORIGINS` for your domain.
4. Configure HTTPS and review Django's deployment checklist.
5. The project currently uses SQLite; update `DATABASES` in `smart_attendance/settings.py` before deploying with another database.
6. Install and use gunicorn as the WSGI server:
   ```bash
   pip install -r requirements-prod.txt
   python manage.py collectstatic --noinput
   gunicorn smart_attendance.wsgi
   ```
   (WhiteNoise is picked up automatically for static files.) Browsers only allow camera access over HTTPS.

### Environment Variables

The application reads these environment variables (from `.env` locally or the deployment environment):

```env
DJANGO_SECRET_KEY=<secure-secret>
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=example.com,www.example.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://example.com,https://www.example.com
```

## 📝 Endpoints

All attendance/student endpoints require login; staff endpoints are scoped to the user's classrooms.
State-changing endpoints are **POST only**.

| Endpoint | Method | Who | Purpose |
|---|---|---|---|
| `/attendance/classrooms/<id>/start/` | GET | staff | Start/resume today's session |
| `/attendance/sessions/<id>/process-frame/` | POST (JSON) | staff | Recognise faces in a camera frame → boxes + newly marked |
| `/attendance/sessions/<id>/status/` | GET | staff | Live roster + counts (JSON) |
| `/attendance/sessions/<id>/end/` · `/reopen/` · `/bulk/` | POST | staff | Lifecycle and bulk actions |
| `/attendance/records/<id>/update/` | POST | staff | Change one status (JSON) |
| `/attendance/api/analytics-data/?days=&classroom_id=` | GET | staff | Chart data (JSON) |
| `/attendance/export/csv/` · `/export/session/<id>/csv/` · `/export/student/<id>/csv/` | GET | staff / parent (own child) | CSV downloads |
| `/students/<id>/` | GET | role-scoped | Student profile & history |
| `/students/<id>/face/add/` · `/face/reset/` | POST | admin | Add face samples / remove face data |
| `/students/import/` | GET/POST | admin | Bulk import from CSV/XLSX |
| `/attendance/leave/` · `/leave/new/` | GET/POST | parent / staff | List and create leave requests |
| `/attendance/leave/<id>/review/` · `/cancel/` | POST | staff / parent | Approve-reject / cancel |

## 🧪 Tests

```bash
python manage.py test        # 94 tests; DeepFace is mocked, so they run with requirements-dev.txt
```

## 🔐 Security Considerations

- Never commit `.env` files or secrets
- Rotate `SECRET_KEY` in production
- Use HTTPS in production
- Validate all user inputs
- Use strong passwords
- Implement rate limiting for API endpoints
- Regular database backups

## 📦 Dependencies

See `requirements.txt` for complete list. Key packages:

- Django 5.2 LTS - Web framework
- OpenCV - Computer vision
- DeepFace (ONNX Runtime) - Face recognition
- openpyxl / reportlab - Excel and PDF
- Pillow - Image processing

## 🤝 Contributing

1. Fork the repository
2. Create feature branch (`git checkout -b feature/AmazingFeature`)
3. Commit changes (`git commit -m 'Add AmazingFeature'`)
4. Push to branch (`git push origin feature/AmazingFeature`)
5. Open a Pull Request

## 📄 License

Add a `LICENSE` file of your choice (none is included yet).

## 📧 Contact & Support

For issues, questions, or suggestions:

- Open an issue on GitHub
- Contact: [your-email@example.com]

## 🎯 Future Enhancements

- [ ] Timetable / per-period attendance (needs more than one session per classroom per day)
- [ ] SMS alerts
- [ ] REST API + token auth for a mobile app
- [ ] Docker + PostgreSQL setup

- [ ] Mobile app for attendance review
- [x] Analytics and attendance insights
- [x] Email notifications (SMS still open)
- [ ] Multi-camera support
- [x] Attendance export to Excel/PDF
- [ ] Biometric attendance integration
- [ ] Real-time attendance dashboard
- [ ] Student mobile app for verification
- [ ] Historical analysis and patterns
- [ ] Export to third-party systems

## 📚 Additional Resources

- [Django Documentation](https://docs.djangoproject.com/)
- [OpenCV Documentation](https://docs.opencv.org/)
- [DeepFace Repository](https://github.com/serengp/deepface)
- [Face Recognition Guide](https://face-recognition.readthedocs.io/)

---

**Last Updated**: December 2026
**Version**: 1.1.0
