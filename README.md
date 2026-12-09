# Examination Management Portal

Flask and SQLite application for managing courses, examinations, examiner access, examination rubrics, slots, bookings, and results.

## Technology

- Python, Flask, Jinja2, HTML, CSS, Bootstrap
- SQLite through Flask-SQLAlchemy
- No JavaScript is used for core application requirements

## Local setup

1. Create and activate a virtual environment: `python -m venv .venv`
2. Install dependencies: `pip install -r requirements.txt`
3. Set a private session key before running outside a local demo: `SECRET_KEY=...` (PowerShell: `$env:SECRET_KEY="..."`).
   The app uses a random local key if `SECRET_KEY` is unset. SQLite is the default; set `DATABASE_URL` to use another supported database.
4. Create the database and pre-existing Admin account: `python seed_admin.py`. The script prompts for the Admin name, email, and password. It creates SQLite tables programmatically and will not create a duplicate Admin.
5. Start the app: `python app.py`, then open `http://127.0.0.1:5000`.

SQLite data is stored under `instance/emp.db`. Admin registration is disabled; Students and Examiners register through the application. Examiner accounts cannot access their dashboard until an Admin approves them.

## Milestone progress

- **Milestone 0 — Repository setup:** complete.
- **Database models and schema setup:** complete (see `models.py` and `seed_admin.py`).
- **Authentication and role-based access:** implemented: Student and Examiner registration, login/logout for all roles, pending Examiner approval, and protected role dashboards.
- **Admin dashboard and examination management:** implemented: summary counts, course and examination management, examination timelines and statuses, rubric criteria creation/editing, Examiner add/approval/deactivation, searchable records, slot listing, booking rescheduling, and Examiner reassignment.
- **Examiner dashboard and slot management:** implemented: profile updates, Admin assignment of examiners to examinations, assigned-exam dashboard, slot creation during the configured window, slot updates/removal before booking, booked-student lists, rubric-based evaluation, published marks and remarks, and examiner ownership checks.
- **Student dashboard and booking system:** implemented: student profile updates, searchable and filterable examinations, available slot details, booking and cancellation within deadlines, schedule and booking history, published marks and feedback, and server-side duplicate, capacity, booking-window, and past-slot checks.
- **Examination booking history and evaluation tracking:** implemented: append-only booking and reschedule history, prior evaluation snapshots, time-based slot/booking/examination completion tracking, status transition history, student-only personal history, examiner ownership checks, Admin-wide records with marks and remarks, and safe Admin rescheduling/reassignment.
- **Responsive UI and Styling (optional):** implemented: consistent Bootstrap-based layouts, tablet and phone breakpoints, horizontally scrollable data tables, touch-friendly controls, keyboard focus styles, and responsive Admin course, examiner, and rubric management pages.
- **Frontend and Backend Validation (optional):** implemented: HTML5 constraints and Flask-side checks for account fields, dates and booking timelines, examiner slot dates and capacity, duplicate/full-slot booking attempts, rubric limits, and finite/in-range evaluation marks.
- **Next:** Complete remaining optional milestones and prepare final project submission materials.

## Notes

- Keep `SECRET_KEY` private and set a strong value for any shared or deployed instance.
- Destructive removal is blocked when a course/examination/rubric has dependent records so examination history is preserved.
- Use one unique Git commit per milestone as required by the project brief.
