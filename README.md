# Examination Management Portal

A Flask web application for coordinating courses, examinations, examiner assignments, student bookings, evaluations, and results.

## Technology

- Python, Flask, Jinja2, HTML, CSS, and Bootstrap
- SQLite through Flask-SQLAlchemy
- Core validation and role permissions are enforced on the server; JavaScript adds the login show/hide password control

## Local setup

1. Create and activate a virtual environment: `python -m venv .venv`
2. Install dependencies: `pip install -r requirements.txt`
3. For a shared or deployed instance, set a private `SECRET_KEY`. In PowerShell: `$env:SECRET_KEY="your-private-key"`. If unset, the app generates a temporary key for local use. SQLite is the default; set `DATABASE_URL` to use another supported database.
4. Create the database and pre-existing Admin account: `python seed_admin.py`. The script prompts for the Admin name, email, and password, creates the tables, and avoids creating a duplicate Admin.
5. Start the app with `python app.py` and open `http://127.0.0.1:5000`.

The default SQLite database is stored at `instance/emp.db`. Admin self-registration is disabled. Students and Examiners can register; Examiner access requires Admin approval.

## Implemented functionality

### Authentication and accounts

- Login and logout for Admins, Examiners, and Students
- Student and Examiner self-registration; Admin accounts are created separately
- Admin approval and activation controls for Examiner accounts
- Role-protected dashboards and profile editing
- Login page show/hide password control

### Admin

- Dashboard totals for courses, examinations, Examiners, Students, slots, and bookings
- Course, examination, and rubric management, including rubric criterion editing
- Examiner approval, activation, and deactivation
- Examination timelines for examiner slot creation and student booking
- Searchable student and Examiner records, examinations, slots, and bookings
- Booking rescheduling and slot Examiner reassignment with history
- Examination status and booking history views

### Examiner

- Dashboard with assigned examinations, slots, booked students, and pending evaluations
- Slot creation only during the configured slot-creation window
- Slot updates or removal before booking starts and before any booking exists
- Slot duration must exactly match the duration set by the Admin
- Booked-student lists and rubric-based evaluation with marks and remarks

### Student

- Search and filter examinations and view available slots
- Book an available slot, with duplicate-booking, booking-window, and capacity checks
- Cancel a booking before the deadline
- View schedule, upcoming examinations, booking and examination history
- View published marks and examiner feedback
- Update profile

### Scheduling, history, and validation

- Capacity limits prevent overbooking; full slots close to further bookings
- Examination booking statuses include Booked, Cancelled, and Completed
- Booking and Examiner assignment changes are retained in history
- Examination status changes from Slot Creation to Booking Open when the scheduled booking start time is reached, and to Closed after the booking end time. The update occurs on the next application request or page refresh.
- Examiners can evaluate only students booked into their own slots, and only after the slot ends
- Server-side validation checks account fields, dates, capacities, rubrics, and evaluation marks
- Responsive layouts support desktop, tablet, and phone screens

## Data and project notes

- Keep `SECRET_KEY` private; configure a stable value for shared or deployed use.
- Deletion of courses, examinations, or rubric criteria is blocked when dependent history or records must be preserved.
- Before submission, manually verify the Admin, Examiner, and Student workflows using separate test accounts and a test examination.
