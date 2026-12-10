import json
import math
import os
import re
from datetime import date, datetime, time
from functools import wraps

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError, OperationalError
from models import (Assessment, AssessmentRevision, Booking, BookingHistory, Course,
                    Examination, ExaminationStatusHistory,
                    ExaminationRubric, ExaminationSlot, ExaminerProfile,
                    RubricScore, SlotAssignmentHistory, User, db)


def create_app(test_config=None):
    app = Flask(__name__)
    os.makedirs(app.instance_path, exist_ok=True)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY") or os.urandom(32),
        SQLALCHEMY_DATABASE_URI=os.environ.get(
            "DATABASE_URL", "sqlite:///emp.db"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        TEMPLATES_AUTO_RELOAD=True,
    )
    if test_config:
        app.config.update(test_config)
    db.init_app(app)

    # create_all is additive: this also installs newly introduced tables such
    # as examination assignments when an existing local database is reused.
    with app.app_context():
        db.create_all()

    @app.before_request
    def load_user():
        user_id = session.get("user_id")
        g.user = db.session.get(User, user_id) if user_id else None
        if g.user and not g.user.is_active:
            session.clear()
            g.user = None
        refresh_completion_statuses()

    def roles_required(*roles):
        def decorator(view):
            @wraps(view)
            def wrapped(*args, **kwargs):
                if not g.user:
                    return redirect(url_for("login", next=request.path))
                if g.user.role not in roles:
                    abort(403)
                if (g.user.role == "Examiner" and
                        (not g.user.examiner_profile or
                         g.user.examiner_profile.status != "Approved")):
                    flash("Your examiner account is awaiting Admin approval.", "warning")
                    return redirect(url_for("pending"))
                return view(*args, **kwargs)
            return wrapped
        return decorator

    def parse_datetime(value):
        if not value:
            return None
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            raise ValueError("Enter a valid date and time.")

    def valid_email(value):
        return bool(
            value
            and len(value) <= 150
            and re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]{2,}", value)
        )

    def account_validation_error(name, email, exclude_user_id=None):
        if not name or len(name) > 120 or not valid_email(email):
            return "Enter a name (120 characters max) and a valid email address."
        query = User.query.filter_by(email=email)
        if exclude_user_id is not None:
            query = query.filter(User.id != exclude_user_id)
        if query.first():
            return "An account with that email already exists."
        return None

    def parse_slot_form(exam):
        slot_date = date.fromisoformat(request.form.get("slot_date", ""))
        start_time = time.fromisoformat(request.form.get("start_time", ""))
        end_time = time.fromisoformat(request.form.get("end_time", ""))
        capacity = request.form.get("capacity", type=int)
        starts_at = datetime.combine(slot_date, start_time)
        if starts_at <= datetime.now():
            raise ValueError("Choose a slot that starts in the future.")
        if end_time <= start_time:
            raise ValueError("The slot end time must be later than its start time.")
        slot_duration_seconds = (
            datetime.combine(slot_date, end_time)
            - datetime.combine(slot_date, start_time)
        ).total_seconds()
        expected_duration_seconds = exam.duration_minutes * 60
        if slot_duration_seconds != expected_duration_seconds:
            raise ValueError(
                f"The slot must be exactly {exam.duration_minutes} minutes "
                "to match this examination's duration."
            )
        if not capacity or capacity < 1:
            raise ValueError("Capacity must be at least one student.")
        return slot_date, start_time, end_time, capacity

    def slot_creation_is_open(exam, now=None):
        now = now or datetime.now()
        return bool(
            exam.status == "Slot Creation"
            and exam.slot_creation_start
            and exam.slot_creation_end
            and exam.slot_creation_start <= now <= exam.slot_creation_end
        )

    def student_booking_is_open(exam, now=None):
        now = now or datetime.now()
        return bool(
            exam.course.status == "Active"
            and exam.status == "Booking Open"
            and exam.booking_start
            and exam.booking_end
            and exam.booking_start <= now <= exam.booking_end
        )

    def slot_can_be_changed(slot, now=None):
        now = now or datetime.now()
        exam = slot.examination
        if exam.status in ("Closed", "Completed"):
            return False
        if exam.status == "Booking Open" and not exam.booking_start:
            return False
        if exam.booking_start and now >= exam.booking_start:
            return False
        return not any(booking.status == "Booked" for booking in slot.bookings)

    def examiner_can_manage_exam(profile, exam):
        return profile.status == "Approved" and exam in profile.assigned_examinations

    def record_exam_status(exam, new_status, details=None, changed_by=None):
        previous_status = exam.status
        if previous_status == new_status:
            return False
        exam.status = new_status
        db.session.add(ExaminationStatusHistory(
            examination=exam,
            previous_status=previous_status,
            new_status=new_status,
            changed_by=changed_by,
            details=details,
        ))
        return True

    def refresh_completion_statuses(now=None):
        """Persist time-based closure/completion while preserving cancelled records."""
        if getattr(g, "completion_statuses_refreshed", False):
            return
        g.completion_statuses_refreshed = True
        now = now or datetime.now()
        changed = False
        for exam in Examination.query.all():
            if exam.status in ("Slot Creation", "Booking Open"):
                if exam.booking_end and now > exam.booking_end:
                    changed = record_exam_status(
                        exam, "Closed", "Booking period ended.") or changed
                elif (exam.status == "Slot Creation" and exam.booking_start
                      and now >= exam.booking_start
                      and (not exam.slot_creation_end
                           or now >= exam.slot_creation_end)):
                    changed = record_exam_status(
                        exam, "Booking Open",
                        "Student booking window opened automatically.",
                    ) or changed

            active_slots = [slot for slot in exam.slots if slot.status != "Cancelled"]
            for slot in active_slots:
                ends_at = datetime.combine(slot.slot_date, slot.end_time)
                if now >= ends_at and slot.status != "Completed":
                    slot.status = "Completed"
                    changed = True
                if now >= ends_at:
                    for booking in slot.bookings:
                        if booking.status == "Booked":
                            booking.status = "Completed"
                            db.session.add(BookingHistory(
                                booking=booking,
                                action="Completed",
                                slot=slot,
                                details="Examination slot finished.",
                            ))
                            changed = True

            if (active_slots and exam.status in ("Booking Open", "Closed")
                    and all(slot.status == "Completed" for slot in active_slots)):
                changed = record_exam_status(
                    exam, "Completed", "All active examination slots finished."
                ) or changed

        if changed:
            db.session.commit()

    @app.route("/")
    def home():
        if g.user:
            return redirect(url_for("dashboard"))
        return render_template("home.html")

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if g.user:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            role = request.form.get("role", "Student")
            department = request.form.get("department", "").strip()
            validation_error = account_validation_error(name, email)
            if validation_error:
                flash(validation_error, "danger")
            elif role not in ("Student", "Examiner"):
                flash("Choose Student or Examiner registration.", "danger")
            elif role == "Examiner" and len(department) > 100:
                flash("Department must be 100 characters or fewer.", "danger")
            elif len(password) < 8 or len(password) > 128:
                flash("Password must contain between 8 and 128 characters.", "danger")
            else:
                user = User(name=name, email=email, role=role, is_active=True)
                user.set_password(password)
                db.session.add(user)
                if role == "Examiner":
                    db.session.add(ExaminerProfile(
                        user=user, department=department or None, status="Pending"))
                db.session.commit()
                flash("Registration complete. Examiner accounts require Admin approval." if role == "Examiner" else "Registration complete. You can now log in.", "success")
                return redirect(url_for("login"))
        return render_template("register.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if g.user:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            user = User.query.filter_by(email=email).first()
            if not user or not user.check_password(request.form.get("password", "")) or not user.is_active:
                flash("Email or password is incorrect, or the account is inactive.", "danger")
            else:
                session.clear()
                session["user_id"] = user.id
                if user.role == "Examiner" and user.examiner_profile and user.examiner_profile.status != "Approved":
                    return redirect(url_for("pending"))
                return redirect(url_for("dashboard"))
        return render_template("login.html")

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        flash("You have been logged out.", "success")
        return redirect(url_for("home"))

    @app.route("/pending")
    def pending():
        if not g.user or g.user.role != "Examiner":
            return redirect(url_for("login"))
        return render_template("pending.html")

    @app.route("/dashboard")
    def dashboard():
        if not g.user:
            return redirect(url_for("login"))
        if g.user.role == "Admin":
            return redirect(url_for("admin_dashboard"))
        if g.user.role == "Examiner":
            if not g.user.examiner_profile or g.user.examiner_profile.status != "Approved":
                return redirect(url_for("pending"))
            return redirect(url_for("examiner_dashboard"))
        return redirect(url_for("student_dashboard"))

    @app.route("/admin")
    @roles_required("Admin")
    def admin_dashboard():
        counts = {
            "courses": Course.query.count(), "examinations": Examination.query.count(),
            "examiners": User.query.filter_by(role="Examiner").count(),
            "students": User.query.filter_by(role="Student").count(),
            "slots": ExaminationSlot.query.count(), "bookings": Booking.query.count(),
        }
        pending_examiners = ExaminerProfile.query.filter_by(status="Pending").count()
        return render_template("admin_dashboard.html", counts=counts,
                               pending_examiners=pending_examiners)

    @app.route("/admin/courses", methods=["GET", "POST"])
    @roles_required("Admin")
    def courses():
        editing = None
        edit_id = request.args.get("edit", type=int)
        if edit_id:
            editing = db.get_or_404(Course, edit_id)
        if request.method == "POST":
            course_id = request.form.get("course_id", type=int)
            course = db.get_or_404(Course, course_id) if course_id else Course()
            code = request.form.get("course_code", "").strip().upper()
            name = request.form.get("course_name", "").strip()
            duplicate = Course.query.filter(Course.course_code == code, Course.id != (course.id or 0)).first()
            status = request.form.get("status", "Active")
            if (not code or len(code) > 30 or not name or len(name) > 150
                    or status not in ("Active", "Inactive") or duplicate):
                flash("Enter a course code (30 characters max), a course name (150 characters max), and a valid status. Course codes must be unique.", "danger")
            else:
                course.course_code, course.course_name = code, name
                course.description = request.form.get("description", "").strip()
                course.status = status
                db.session.add(course)
                db.session.commit()
                flash("Course saved.", "success")
                return redirect(url_for("courses"))
        return render_template("courses.html", courses=Course.query.order_by(Course.id).all(), editing=editing)

    @app.route("/admin/courses/<int:course_id>/delete", methods=["POST"])
    @roles_required("Admin")
    def delete_course(course_id):
        course = db.get_or_404(Course, course_id)
        if course.examinations:
            flash("This course has examinations. Remove or reassign them before deleting the course.", "warning")
        else:
            db.session.delete(course)
            db.session.commit()
            flash("Course deleted.", "success")
        return redirect(url_for("courses"))

    @app.route("/admin/examinations", methods=["GET", "POST"])
    @roles_required("Admin")
    def examinations():
        refresh_completion_statuses()
        editing = db.get_or_404(Examination, request.args.get("edit", type=int)) if request.args.get("edit", type=int) else None
        if request.method == "POST":
            exam_id = request.form.get("exam_id", type=int)
            exam = db.get_or_404(Examination, exam_id) if exam_id else Examination()
            previous_status = exam.status if exam_id else None
            try:
                exam.course_id = request.form.get("course_id", type=int)
                exam.name = request.form.get("name", "").strip()
                exam.examination_type = request.form.get("examination_type", "")
                exam.duration_minutes = request.form.get("duration_minutes", type=int)
                exam.maximum_marks = request.form.get("maximum_marks", type=int)
                exam.status = request.form.get("status", "Draft")
                if exam.status not in ["Draft", "Slot Creation", "Booking Open", "Closed", "Completed"]:
                    raise ValueError("Choose a valid examination status.")
                exam.slot_creation_start = parse_datetime(request.form.get("slot_creation_start"))
                exam.slot_creation_end = parse_datetime(request.form.get("slot_creation_end"))
                exam.booking_start = parse_datetime(request.form.get("booking_start"))
                exam.booking_end = parse_datetime(request.form.get("booking_end"))
                course = db.session.get(Course, exam.course_id) if exam.course_id else None
                if (not course or not exam.name or len(exam.name) > 150
                        or not exam.duration_minutes or exam.duration_minutes <= 0
                        or not exam.maximum_marks or exam.maximum_marks <= 0):
                    raise ValueError("Course, name, positive duration and positive maximum marks are required.")
                if exam.examination_type not in ("Viva", "Practical", "Project Demo", "Assessment"):
                    raise ValueError("Choose a valid examination type.")
                for start, end, label in ((exam.slot_creation_start, exam.slot_creation_end, "Slot creation"), (exam.booking_start, exam.booking_end, "Booking")):
                    if bool(start) != bool(end):
                        raise ValueError(label + " start and end must both be set.")
                    if start and end and start >= end:
                        raise ValueError(label + " start must be before its end.")
                if (exam.slot_creation_end and exam.booking_start
                        and exam.slot_creation_end > exam.booking_start):
                    raise ValueError("Student booking must start after slot creation closes.")
                if exam.status in ("Slot Creation", "Booking Open"):
                    if not exam.slot_creation_start or not exam.slot_creation_end:
                        raise ValueError("Set both slot-creation dates before opening examiner slot creation.")
                    if course.status != "Active":
                        raise ValueError("Activate the course before opening examination scheduling.")
                    if exam.slot_creation_end <= datetime.now() and exam.status == "Slot Creation":
                        raise ValueError("The slot-creation period must still be open or in the future.")
                if exam.status == "Booking Open":
                    if not exam.booking_start or not exam.booking_end:
                        raise ValueError("Set both booking dates before opening student booking.")
                    if exam.booking_end <= datetime.now():
                        raise ValueError("The booking deadline must be in the future.")
                    if exam.slot_creation_end > datetime.now():
                        raise ValueError("Student booking can open after the slot-creation period ends.")
                try:
                    examiner_ids = {int(value) for value in request.form.getlist("examiner_ids")}
                except ValueError:
                    raise ValueError("Choose valid approved examiners.")
                assigned = ExaminerProfile.query.filter(
                    ExaminerProfile.id.in_(examiner_ids),
                    ExaminerProfile.status == "Approved",
                    ExaminerProfile.user.has(is_active=True),
                ).all() if examiner_ids else []
                if len(assigned) != len(examiner_ids):
                    raise ValueError("Only active, approved examiners can be assigned.")
                if exam.status in ("Slot Creation", "Booking Open") and not assigned:
                    raise ValueError("Assign at least one approved examiner before opening slot creation.")
                if exam.status == "Booking Open" and not any(
                    slot.status == "Available"
                    and slot.available_seats > 0
                    and datetime.combine(slot.slot_date, slot.start_time) > datetime.now()
                    for slot in exam.slots
                ):
                    raise ValueError("Create at least one future slot with available seats before opening student booking.")
                exam.assigned_examiners = assigned
                db.session.add(exam)
                if previous_status != exam.status:
                    db.session.add(ExaminationStatusHistory(
                        examination=exam,
                        previous_status=previous_status,
                        new_status=exam.status,
                        changed_by=g.user,
                        details="Status updated by Admin.",
                    ))
                db.session.commit()
                flash("Examination saved.", "success")
                return redirect(url_for("examinations"))
            except (ValueError, TypeError) as exc:
                db.session.rollback()
                flash(str(exc) or "Enter valid examination details.", "danger")
        return render_template(
            "examinations.html",
            examinations=Examination.query.order_by(Examination.id.desc()).all(),
            courses=Course.query.order_by(Course.course_code).all(),
            editing=editing,
            available_examiners=ExaminerProfile.query.join(User).filter(
                ExaminerProfile.status == "Approved", User.is_active.is_(True)
            ).order_by(User.name).all(),
            types=["Viva", "Practical", "Project Demo", "Assessment"],
            statuses=["Draft", "Slot Creation", "Booking Open", "Closed", "Completed"],
        )

    @app.route("/admin/examinations/<int:exam_id>/delete", methods=["POST"])
    @roles_required("Admin")
    def delete_examination(exam_id):
        exam = db.get_or_404(Examination, exam_id)
        if exam.slots or exam.rubrics or exam.status_history:
            flash("This examination has slots or rubrics. Preserve its history and close it instead of deleting it.", "warning")
        else:
            db.session.delete(exam)
            db.session.commit()
            flash("Examination deleted.", "success")
        return redirect(url_for("examinations"))

    @app.route("/admin/examinations/<int:exam_id>/rubrics", methods=["GET", "POST"])
    @roles_required("Admin")
    def rubrics(exam_id):
        exam = db.get_or_404(Examination, exam_id)
        editing = db.get_or_404(ExaminationRubric, request.args.get("edit", type=int)) if request.args.get("edit", type=int) else None
        if editing and editing.examination_id != exam.id:
            abort(404)
        if request.method == "POST":
            criterion = request.form.get("criterion_name", "").strip()
            try:
                maximum = float(request.form.get("maximum_marks", ""))
                weightage = float(request.form.get("weightage", ""))
                if (not criterion or len(criterion) > 150
                        or not math.isfinite(maximum) or maximum <= 0
                        or maximum > exam.maximum_marks
                        or not math.isfinite(weightage) or weightage <= 0
                        or weightage > 100):
                    raise ValueError()
                rubric_id = request.form.get("rubric_id", type=int)
                if rubric_id:
                    rubric = db.get_or_404(ExaminationRubric, rubric_id)
                    if rubric.examination_id != exam.id:
                        abort(404)
                else:
                    rubric = None
                duplicate = ExaminationRubric.query.filter(
                    ExaminationRubric.examination_id == exam.id,
                    ExaminationRubric.criterion_name == criterion,
                    ExaminationRubric.id != (rubric.id if rubric else 0),
                ).first()
                if duplicate:
                    raise ValueError()
                if rubric is None:
                    rubric = ExaminationRubric(examination=exam)
                rubric.criterion_name = criterion
                rubric.maximum_marks = maximum
                rubric.weightage = weightage
                rubric.description = request.form.get("description", "").strip()
                db.session.add(rubric)
                db.session.commit()
                flash("Rubric criterion saved.", "success")
                return redirect(url_for("rubrics", exam_id=exam.id))
            except (TypeError, ValueError):
                db.session.rollback()
                flash("Enter a criterion, positive marks within the exam maximum, and a weightage from 0.01 to 100.", "danger")
        return render_template("rubrics.html", exam=exam, editing=editing)

    @app.route("/admin/rubrics/<int:rubric_id>/delete", methods=["POST"])
    @roles_required("Admin")
    def delete_rubric(rubric_id):
        rubric = db.get_or_404(ExaminationRubric, rubric_id)
        exam_id = rubric.examination_id
        if rubric.scores:
            flash("This criterion has evaluation records and cannot be deleted.", "warning")
        else:
            db.session.delete(rubric)
            db.session.commit()
            flash("Rubric criterion deleted.", "success")
        return redirect(url_for("rubrics", exam_id=exam_id))

    @app.route("/admin/examiners")
    @roles_required("Admin")
    def examiners():
        query = ExaminerProfile.query.join(User)
        search = request.args.get("q", "").strip()
        if search:
            query = query.filter((User.name.ilike("%" + search + "%")) | (User.email.ilike("%" + search + "%")) | (User.id == int(search) if search.isdigit() else False))
        return render_template("examiners.html", examiners=query.order_by(ExaminerProfile.id.desc()).all())

    @app.route("/admin/examiners/add", methods=["POST"])
    @roles_required("Admin")
    def add_examiner():
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        department = request.form.get("department", "").strip()
        validation_error = account_validation_error(name, email)
        if validation_error:
            flash(validation_error, "danger")
        elif len(password) < 8 or len(password) > 128:
            flash("Password must contain between 8 and 128 characters.", "danger")
        elif len(department) > 100:
            flash("Department must be 100 characters or fewer.", "danger")
        else:
            user = User(name=name, email=email, role="Examiner", is_active=True)
            user.set_password(password)
            db.session.add(user)
            db.session.add(ExaminerProfile(user=user,
                department=department or None,
                status="Pending"))
            db.session.commit()
            flash("Examiner added. Approve the account to grant dashboard access.", "success")
        return redirect(url_for("examiners"))

    @app.route("/admin/examiners/<int:profile_id>/<action>", methods=["POST"])
    @roles_required("Admin")
    def examiner_action(profile_id, action):
        profile = db.get_or_404(ExaminerProfile, profile_id)
        if action not in ("approve", "deactivate", "activate"):
            abort(404)
        if action == "approve":
            profile.status = "Approved"
        elif action == "deactivate":
            profile.status, profile.user.is_active = "Deactivated", False
        else:
            profile.status, profile.user.is_active = "Approved", True
        db.session.commit()
        flash("Examiner status updated.", "success")
        return redirect(url_for("examiners"))

    @app.route("/admin/records")
    @roles_required("Admin")
    def records():
        refresh_completion_statuses()
        search = request.args.get("q", "").strip()
        students = User.query.filter_by(role="Student")
        examiners = ExaminerProfile.query.join(User).filter(User.role == "Examiner")
        exams = Examination.query
        bookings = Booking.query.join(User, Booking.student_id == User.id)
        if search:
            students = students.filter((User.name.ilike("%" + search + "%")) | (User.email.ilike("%" + search + "%")) | (User.id == int(search) if search.isdigit() else False))
            examiners = examiners.filter((User.name.ilike("%" + search + "%")) | (User.email.ilike("%" + search + "%")) | (User.id == int(search) if search.isdigit() else False))
            exams = exams.filter((Examination.name.ilike("%" + search + "%")) | (Examination.id == int(search) if search.isdigit() else False))
            bookings = bookings.filter((User.name.ilike("%" + search + "%")) | (Booking.id == int(search) if search.isdigit() else False))
        available_examiners = ExaminerProfile.query.join(User).filter(
            ExaminerProfile.status == "Approved", User.is_active.is_(True)
        ).order_by(User.name).all()
        return render_template(
            "records.html",
            students=students.order_by(User.name).all(),
            examiners=examiners.order_by(User.name).all(),
            examinations=exams.all(),
            slots=ExaminationSlot.query.order_by(ExaminationSlot.slot_date).all(),
            bookings=bookings.order_by(Booking.id.desc()).all(),
            available_examiners=available_examiners,
        )

    @app.route("/admin/bookings/<int:booking_id>/reschedule", methods=["POST"])
    @roles_required("Admin")
    def reschedule_booking(booking_id):
        slot_id = request.form.get("slot_id", type=int)
        if not slot_id:
            abort(404)

        try:
            # Lock this booking first so two Admins cannot move the same row
            # concurrently, then lock the target slot for capacity accounting.
            locked_booking = db.session.execute(
                update(Booking)
                .where(Booking.id == booking_id)
                .values(slot_id=Booking.slot_id)
            )
            if locked_booking.rowcount != 1:
                abort(404)
            booking = db.get_or_404(Booking, booking_id)
            db.session.refresh(booking)
            # Take the target slot's write lock before checking seats. This is
            # the same serialization point used by student booking.
            db.session.execute(
                update(ExaminationSlot)
                .where(ExaminationSlot.id == slot_id)
                .values(status=ExaminationSlot.status)
            )
            slot = db.get_or_404(ExaminationSlot, slot_id)
            db.session.refresh(slot)
            old_slot = booking.slot
            target_booked_count = db.session.query(func.count(Booking.id)).filter(
                Booking.slot_id == slot.id, Booking.status == "Booked"
            ).scalar()

            # Recheck capacity from the database after taking the slot lock;
            # ORM relationship collections may have been loaded before locking.
            if slot.status not in ("Cancelled", "Completed"):
                slot.status = (
                    "Full" if target_booked_count >= slot.capacity else "Available"
                )

            if booking.status != "Booked":
                flash("Only an active booking can be rescheduled; completed and cancelled history is preserved.", "warning")
            elif booking.assessment is not None:
                flash("A booking with an evaluation cannot be rescheduled.", "warning")
            elif slot.id == old_slot.id:
                flash("This student is already assigned to that slot.", "info")
            elif (slot.examination_id != old_slot.examination_id
                  or slot.status != "Available"
                  or datetime.combine(slot.slot_date, slot.start_time) <= datetime.now()
                  or target_booked_count >= slot.capacity):
                flash("Choose a future available slot for the same examination.", "danger")
            else:
                booking.slot_id = slot.id
                db.session.flush()
                db.session.add(BookingHistory(
                    booking=booking,
                    action="Rescheduled",
                    slot=slot,
                    previous_slot=old_slot,
                    details="Admin rescheduled the examination booking.",
                ))
                old_remaining = db.session.query(func.count(Booking.id)).filter(
                    Booking.slot_id == old_slot.id, Booking.status == "Booked"
                ).scalar()
                new_count = db.session.query(func.count(Booking.id)).filter(
                    Booking.slot_id == slot.id, Booking.status == "Booked"
                ).scalar()
                if old_slot.status == "Full" and old_remaining < old_slot.capacity:
                    old_slot.status = "Available"
                slot.status = "Full" if new_count >= slot.capacity else "Available"
                db.session.commit()
                flash("Booking rescheduled. The previous slot remains in the history.", "success")
        except (IntegrityError, OperationalError):
            db.session.rollback()
            flash("That slot changed while the booking was being moved. Choose another available slot.", "warning")
        return redirect(url_for("records"))

    @app.route("/admin/slots/<int:slot_id>/examiner", methods=["POST"])
    @roles_required("Admin")
    def change_slot_examiner(slot_id):
        refresh_completion_statuses()
        slot = db.get_or_404(ExaminationSlot, slot_id)
        profile = db.get_or_404(ExaminerProfile, request.form.get("examiner_id", type=int))
        db.session.execute(
            update(ExaminationSlot)
            .where(ExaminationSlot.id == slot.id)
            .values(status=ExaminationSlot.status)
        )
        db.session.refresh(slot)
        db.session.execute(
            update(ExaminerProfile)
            .where(ExaminerProfile.id == profile.id)
            .values(status=ExaminerProfile.status)
        )
        db.session.refresh(profile)
        if profile.status != "Approved" or not profile.user.is_active:
            flash("Only an approved examiner can be assigned.", "danger")
        elif profile.id == slot.examiner_id:
            flash("This examiner is already assigned to the slot.", "info")
        elif (slot.status in ("Cancelled", "Completed")
              or datetime.combine(slot.slot_date, slot.end_time) <= datetime.now()
              or any(booking.status == "Completed" or booking.assessment
                     for booking in slot.bookings)):
            flash("Past, cancelled, completed, or evaluated slots keep their historical examiner.", "warning")
        else:
            conflict = ExaminationSlot.query.filter(
                ExaminationSlot.examiner_id == profile.id,
                ExaminationSlot.id != slot.id,
                ExaminationSlot.slot_date == slot.slot_date,
                ExaminationSlot.start_time < slot.end_time,
                ExaminationSlot.end_time > slot.start_time,
                ExaminationSlot.status.notin_(("Cancelled", "Completed")),
            ).first()
            if conflict:
                flash("That examiner already has an overlapping slot.", "danger")
            else:
                previous_examiner = slot.examiner
                if slot.examination not in profile.assigned_examinations:
                    profile.assigned_examinations.append(slot.examination)
                db.session.add(SlotAssignmentHistory(
                    slot=slot,
                    previous_examiner=previous_examiner,
                    new_examiner=profile,
                    changed_by=g.user,
                    details="Admin reassigned the examination slot.",
                ))
                slot.examiner_id = profile.id
                db.session.commit()
                flash("Slot examiner assignment updated and recorded.", "success")
        return redirect(url_for("records"))

    @app.route("/examiner")
    @roles_required("Examiner")
    def examiner_dashboard():
        refresh_completion_statuses()
        profile = g.user.examiner_profile
        assigned_exams = sorted(profile.assigned_examinations, key=lambda exam: exam.name.casefold())
        slots = ExaminationSlot.query.filter_by(examiner_id=profile.id).order_by(
            ExaminationSlot.slot_date, ExaminationSlot.start_time
        ).all()
        bookings = Booking.query.join(ExaminationSlot).filter(
            ExaminationSlot.examiner_id == profile.id
        ).order_by(Booking.booking_date.desc()).all()
        pending_evaluations = sum(
            1 for booking in bookings
            if booking.status in ("Booked", "Completed")
            and (not booking.assessment or booking.assessment.status == "Pending")
        )
        booked_count = sum(1 for booking in bookings if booking.status == "Booked")
        open_exams = [exam for exam in assigned_exams if slot_creation_is_open(exam)]
        return render_template(
            "examiner_dashboard.html",
            assigned_exams=assigned_exams,
            open_exams=open_exams,
            slots=slots,
            bookings=bookings,
            booked_count=booked_count,
            pending_evaluations=pending_evaluations,
            now=datetime.now(),
        )

    @app.route("/examiner/profile", methods=["GET", "POST"])
    @roles_required("Examiner")
    def examiner_profile():
        profile = g.user.examiner_profile
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            validation_error = account_validation_error(
                name, email, exclude_user_id=g.user.id)
            if validation_error:
                flash(validation_error, "danger")
            else:
                g.user.name = name
                g.user.email = email
                contact = request.form.get("contact_details", "").strip()
                department = request.form.get("department", "").strip()
                if len(contact) > 100 or len(department) > 100:
                    db.session.rollback()
                    flash("Contact details and department must be 100 characters or fewer.", "danger")
                    return render_template("examiner_profile.html", profile=profile)
                profile.contact_details = contact or None
                profile.department = department or None
                db.session.commit()
                flash("Your profile has been updated.", "success")
                return redirect(url_for("examiner_profile"))
        return render_template("examiner_profile.html", profile=profile)

    @app.route("/examiner/slots/new", methods=["GET", "POST"])
    @roles_required("Examiner")
    def create_examiner_slot():
        profile = g.user.examiner_profile
        now = datetime.now()
        eligible_exams = [
            exam for exam in profile.assigned_examinations
            if slot_creation_is_open(exam, now)
        ]
        if request.method == "POST":
            exam_id = request.form.get("examination_id", type=int)
            exam = db.session.get(Examination, exam_id) if exam_id else None
            if not exam or not examiner_can_manage_exam(profile, exam):
                abort(403)
            if not slot_creation_is_open(exam, now):
                flash("Slots can only be created during the Admin-configured slot creation window.", "warning")
            else:
                try:
                    slot_date, start_time, end_time, capacity = parse_slot_form(exam)
                    db.session.execute(
                        update(ExaminerProfile)
                        .where(ExaminerProfile.id == profile.id)
                        .values(status=ExaminerProfile.status)
                    )
                    db.session.refresh(profile)
                    conflict = ExaminationSlot.query.filter(
                        ExaminationSlot.examiner_id == profile.id,
                        ExaminationSlot.slot_date == slot_date,
                        ExaminationSlot.start_time < end_time,
                        ExaminationSlot.end_time > start_time,
                    ).first()
                    if conflict:
                        raise ValueError("This time overlaps another slot on your schedule.")
                    slot = ExaminationSlot(
                        examination=exam,
                        examiner=profile,
                        slot_date=slot_date,
                        start_time=start_time,
                        end_time=end_time,
                        capacity=capacity,
                        status="Available",
                    )
                    db.session.add(slot)
                    db.session.commit()
                    flash("Examination slot created.", "success")
                    return redirect(url_for("examiner_dashboard"))
                except (TypeError, ValueError) as exc:
                    db.session.rollback()
                    flash(str(exc) or "Enter valid slot details.", "danger")
                except IntegrityError:
                    db.session.rollback()
                    flash("A slot already exists at that start time.", "danger")
        return render_template(
            "examiner_slot_form.html",
            editing=None,
            examinations=eligible_exams,
            selected_exam=(request.form.get("examination_id", type=int)
                           or request.args.get("examination_id", type=int)),
            now_date=date.today().isoformat(),
        )

    @app.route("/examiner/slots/<int:slot_id>/edit", methods=["GET", "POST"])
    @roles_required("Examiner")
    def edit_examiner_slot(slot_id):
        profile = g.user.examiner_profile
        slot = db.get_or_404(ExaminationSlot, slot_id)
        if slot.examiner_id != profile.id:
            abort(403)
        if request.method == "POST":
            db.session.execute(
                update(ExaminationSlot)
                .where(ExaminationSlot.id == slot.id)
                .values(status=ExaminationSlot.status)
            )
            db.session.refresh(slot)
            db.session.execute(
                update(ExaminerProfile)
                .where(ExaminerProfile.id == profile.id)
                .values(status=ExaminerProfile.status)
            )
            db.session.refresh(profile)
        if not slot_can_be_changed(slot):
            flash("This slot can no longer be changed because student booking has started or a booking exists.", "warning")
            return redirect(url_for("examiner_dashboard"))
        if request.method == "POST":
            try:
                slot_date, start_time, end_time, capacity = parse_slot_form(slot.examination)
                conflict = ExaminationSlot.query.filter(
                    ExaminationSlot.id != slot.id,
                    ExaminationSlot.examiner_id == profile.id,
                    ExaminationSlot.slot_date == slot_date,
                    ExaminationSlot.start_time < end_time,
                    ExaminationSlot.end_time > start_time,
                ).first()
                if conflict:
                    raise ValueError("This time overlaps another slot on your schedule.")
                slot.slot_date, slot.start_time, slot.end_time = slot_date, start_time, end_time
                slot.capacity = capacity
                db.session.commit()
                flash("Examination slot updated.", "success")
                return redirect(url_for("examiner_dashboard"))
            except (TypeError, ValueError) as exc:
                db.session.rollback()
                flash(str(exc) or "Enter valid slot details.", "danger")
            except IntegrityError:
                db.session.rollback()
                flash("A slot already exists at that start time.", "danger")
        return render_template(
            "examiner_slot_form.html",
            editing=slot,
            examinations=[slot.examination],
            selected_exam=slot.examination_id,
            now_date=date.today().isoformat(),
        )

    @app.route("/examiner/slots/<int:slot_id>/delete", methods=["POST"])
    @roles_required("Examiner")
    def delete_examiner_slot(slot_id):
        slot = db.get_or_404(ExaminationSlot, slot_id)
        if slot.examiner_id != g.user.examiner_profile.id:
            abort(403)
        if not slot_can_be_changed(slot) or slot.bookings:
            flash("This slot cannot be removed after booking has started or a booking record exists.", "warning")
        else:
            db.session.delete(slot)
            db.session.commit()
            flash("Examination slot removed.", "success")
        return redirect(url_for("examiner_dashboard"))

    @app.route("/examiner/slots/<int:slot_id>/students")
    @roles_required("Examiner")
    def examiner_slot_students(slot_id):
        refresh_completion_statuses()
        slot = db.get_or_404(ExaminationSlot, slot_id)
        if slot.examiner_id != g.user.examiner_profile.id:
            abort(403)
        bookings = Booking.query.filter_by(slot_id=slot.id).order_by(
            Booking.booking_date
        ).all()
        return render_template("examiner_students.html", slot=slot, bookings=bookings)

    @app.route("/examiner/bookings/<int:booking_id>/evaluate", methods=["GET", "POST"])
    @roles_required("Examiner")
    def evaluate_booking(booking_id):
        refresh_completion_statuses()
        profile = g.user.examiner_profile
        booking = db.get_or_404(Booking, booking_id)
        if booking.slot.examiner_id != profile.id:
            abort(403)
        if booking.status not in ("Booked", "Completed"):
            abort(404)
        slot_ends_at = datetime.combine(booking.slot.slot_date, booking.slot.end_time)
        if datetime.now() < slot_ends_at:
            flash("Evaluation becomes available after the scheduled slot has ended.", "warning")
            return redirect(url_for("examiner_slot_students", slot_id=booking.slot_id))
        exam = booking.slot.examination
        rubrics_for_exam = ExaminationRubric.query.filter_by(
            examination_id=exam.id
        ).order_by(ExaminationRubric.id).all()
        if not rubrics_for_exam:
            flash("Ask the Admin to add evaluation rubrics before submitting marks.", "warning")
            return redirect(url_for("examiner_slot_students", slot_id=booking.slot_id))
        assessment = Assessment.query.filter_by(booking_id=booking.id).first()
        if request.method == "POST":
            try:
                submitted_scores = {}
                for rubric in rubrics_for_exam:
                    marks = float(request.form.get("score_" + str(rubric.id), ""))
                    if (not math.isfinite(marks) or marks < 0
                            or not math.isfinite(rubric.maximum_marks)
                            or rubric.maximum_marks <= 0
                            or marks > rubric.maximum_marks):
                        raise ValueError(
                            "Marks for " + rubric.criterion_name +
                            " must be between 0 and " + str(rubric.maximum_marks) + "."
                        )
                    submitted_scores[rubric.id] = marks
                remarks = request.form.get("remarks", "").strip()
                total_weight = sum(rubric.weightage for rubric in rubrics_for_exam)
                if not math.isfinite(total_weight) or total_weight <= 0:
                    raise ValueError("The examination rubric weights must add up to more than zero.")
                weighted_ratio = sum(
                    (submitted_scores[rubric.id] / rubric.maximum_marks)
                    * rubric.weightage
                    for rubric in rubrics_for_exam
                ) / total_weight
                total_marks = round(weighted_ratio * exam.maximum_marks, 2)
                if assessment and assessment.status == "Published":
                    previous_scores = [
                        {"criterion": score.rubric.criterion_name,
                         "marks_awarded": score.marks_awarded}
                        for score in assessment.rubric_scores
                    ]
                    db.session.add(AssessmentRevision(
                        assessment=assessment,
                        examiner_id=assessment.examiner_id,
                        total_marks=assessment.total_marks,
                        remarks=assessment.remarks,
                        rubric_scores=json.dumps(previous_scores),
                        evaluated_at=assessment.evaluated_at,
                    ))
                if assessment is None:
                    assessment = Assessment(
                        booking=booking,
                        examiner=profile,
                        status="Published",
                    )
                    db.session.add(assessment)
                    db.session.flush()
                assessment.total_marks = total_marks
                assessment.remarks = remarks
                assessment.status = "Published"
                assessment.evaluated_at = datetime.now()
                assessment.examiner_id = profile.id
                existing_scores = {score.rubric_id: score for score in assessment.rubric_scores}
                for rubric in rubrics_for_exam:
                    score = existing_scores.get(rubric.id)
                    if score is None:
                        score = RubricScore(assessment=assessment, rubric=rubric)
                        db.session.add(score)
                    score.marks_awarded = submitted_scores[rubric.id]
                if booking.status == "Booked":
                    booking.status = "Completed"
                    db.session.add(BookingHistory(
                        booking=booking,
                        action="Completed",
                        slot=booking.slot,
                        details="Evaluation submitted by assigned Examiner.",
                    ))
                db.session.commit()
                flash("Evaluation submitted and result published.", "success")
                return redirect(url_for("examiner_slot_students", slot_id=booking.slot_id))
            except (TypeError, ValueError) as exc:
                db.session.rollback()
                flash(str(exc) or "Enter a valid score for every rubric criterion.", "danger")
        score_values = {
            score.rubric_id: score.marks_awarded
            for score in assessment.rubric_scores
        } if assessment else {}
        return render_template(
            "examiner_evaluate.html",
            booking=booking,
            rubrics=rubrics_for_exam,
            assessment=assessment,
            score_values=score_values,
        )

    @app.route("/student")
    @roles_required("Student")
    def student_dashboard():
        refresh_completion_statuses()
        now, today = datetime.now(), date.today()
        bookings = Booking.query.join(ExaminationSlot).filter(
            Booking.student_id == g.user.id
        ).order_by(ExaminationSlot.slot_date, ExaminationSlot.start_time).all()
        bookable = [exam for exam in Examination.query.join(Course).filter(
            Course.status == "Active", Examination.status == "Booking Open"
        ).all() if student_booking_is_open(exam, now)]
        counts = {
            "Available examinations": len(bookable),
            "My bookings": len(bookings),
            "Upcoming examinations": sum(
                1 for booking in bookings
                if booking.status == "Booked" and booking.slot.slot_date >= today
            ),
            "Published results": sum(
                1 for booking in bookings
                if booking.assessment and booking.assessment.status == "Published"
            ),
        }
        return render_template(
            "role_dashboard.html", title="Student dashboard", slots=[],
            bookings=bookings, counts=counts, now=now, today=today,
        )

    @app.route("/student/history")
    @roles_required("Student")
    def student_history():
        refresh_completion_statuses()
        bookings = Booking.query.join(ExaminationSlot).filter(
            Booking.student_id == g.user.id
        ).order_by(ExaminationSlot.slot_date.desc(),
                   ExaminationSlot.start_time.desc(),
                   Booking.booking_date.desc()).all()
        return render_template("student_history.html", bookings=bookings)

    @app.route("/student/profile", methods=["GET", "POST"])
    @roles_required("Student")
    def student_profile():
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            validation_error = account_validation_error(
                name, email, exclude_user_id=g.user.id)
            if validation_error:
                flash(validation_error, "danger")
            else:
                g.user.name, g.user.email = name, email
                db.session.commit()
                flash("Your profile has been updated.", "success")
                return redirect(url_for("student_profile"))
        return render_template("student_profile.html")

    @app.route("/student/examinations")
    @roles_required("Student")
    def student_examinations():
        refresh_completion_statuses()
        now = datetime.now()
        query = Examination.query.join(Course).filter(
            Course.status == "Active",
            Examination.status.in_(
                ["Slot Creation", "Booking Open", "Closed", "Completed"]
            ),
        )
        search = request.args.get("q", "").strip()
        course_id = request.args.get("course_id", type=int)
        exam_type = request.args.get("type", "").strip()
        availability = request.args.get("availability", "all")
        if search:
            pattern = "%" + search + "%"
            query = query.filter(
                Examination.name.ilike(pattern)
                | Examination.examination_type.ilike(pattern)
                | Course.course_code.ilike(pattern)
                | Course.course_name.ilike(pattern)
            )
        if course_id:
            query = query.filter(Examination.course_id == course_id)
        if exam_type in ("Viva", "Practical", "Project Demo", "Assessment"):
            query = query.filter(Examination.examination_type == exam_type)
        exams = query.order_by(Course.course_code, Examination.name).all()
        if availability == "open":
            exams = [exam for exam in exams if student_booking_is_open(exam, now)]
        elif availability == "closed":
            exams = [exam for exam in exams if not student_booking_is_open(exam, now)]
        slot_counts = {}
        for exam in exams:
            slots = ExaminationSlot.query.filter_by(
                examination_id=exam.id
            ).filter(ExaminationSlot.status != "Cancelled").all()
            slot_counts[exam.id] = sum(
                1 for slot in slots
                if slot.status == "Available" and slot.available_seats > 0
            )
        return render_template(
            "student_examinations.html",
            examinations=exams,
            courses=Course.query.filter_by(status="Active").order_by(Course.course_code).all(),
            types=["Viva", "Practical", "Project Demo", "Assessment"],
            slot_counts=slot_counts,
            now=now,
            student_booking_is_open=student_booking_is_open,
        )

    @app.route("/student/examinations/<int:exam_id>")
    @roles_required("Student")
    def student_examination_detail(exam_id):
        refresh_completion_statuses()
        exam = db.get_or_404(Examination, exam_id)
        if exam.course.status != "Active" or exam.status == "Draft":
            abort(404)
        now = datetime.now()
        slots = ExaminationSlot.query.filter_by(
            examination_id=exam.id
        ).filter(ExaminationSlot.status != "Cancelled").order_by(
            ExaminationSlot.slot_date, ExaminationSlot.start_time
        ).all()
        existing_booking = Booking.query.join(ExaminationSlot).filter(
            Booking.student_id == g.user.id,
            Booking.status.in_(["Booked", "Completed"]),
            ExaminationSlot.examination_id == exam.id,
        ).first()
        return render_template(
            "student_examination_detail.html",
            exam=exam,
            slots=slots,
            existing_booking=existing_booking,
            booking_open=student_booking_is_open(exam, now),
            today=date.today(),
            current_time=datetime.now().time(),
        )

    @app.route("/student/slots/<int:slot_id>/book", methods=["POST"])
    @roles_required("Student")
    def book_exam_slot(slot_id):
        slot = db.get_or_404(ExaminationSlot, slot_id)
        try:
            # Obtain SQLite's writer lock before checking duplicates and capacity.
            db.session.execute(
                update(ExaminationSlot)
                .where(ExaminationSlot.id == slot.id)
                .values(status=ExaminationSlot.status)
            )
            slot = db.get_or_404(ExaminationSlot, slot_id)
            db.session.refresh(slot)
            exam = slot.examination
            if not student_booking_is_open(exam):
                flash("Student booking is not open for this examination.", "warning")
            elif datetime.combine(slot.slot_date, slot.start_time) <= datetime.now():
                flash("This examination slot has already started.", "warning")
            elif slot.status in ("Cancelled", "Completed"):
                flash("This examination slot is no longer available.", "warning")
            else:
                duplicate = Booking.query.join(ExaminationSlot).filter(
                    Booking.student_id == g.user.id,
                    Booking.status.in_(["Booked", "Completed"]),
                    ExaminationSlot.examination_id == exam.id,
                ).first()
                if duplicate:
                    flash("You already have an active or completed booking for this examination.", "warning")
                else:
                    booked_count = db.session.query(func.count(Booking.id)).filter(
                        Booking.slot_id == slot.id,
                        Booking.status == "Booked",
                    ).scalar()
                    if booked_count >= slot.capacity:
                        slot.status = "Full"
                        flash("This slot is full. Choose another available time.", "warning")
                    else:
                        if slot.status == "Full":
                            slot.status = "Available"
                        booking = Booking(
                            student_id=g.user.id,
                            slot_id=slot.id,
                            status="Booked",
                        )
                        db.session.add(booking)
                        db.session.flush()
                        db.session.add(BookingHistory(
                            booking=booking,
                            action="Booked",
                            slot=slot,
                            details="Student booked an examination slot.",
                        ))
                        if booked_count + 1 >= slot.capacity:
                            slot.status = "Full"
                        db.session.commit()
                        flash("Your examination slot is booked.", "success")
                        return redirect(url_for("student_dashboard"))
            db.session.commit()
        except (IntegrityError, OperationalError):
            db.session.rollback()
            flash("The slot changed while you were booking. Please try again.", "warning")
        return redirect(url_for("student_examination_detail", exam_id=slot.examination_id))

    @app.route("/student/bookings/<int:booking_id>/cancel", methods=["POST"])
    @roles_required("Student")
    def cancel_student_booking(booking_id):
        refresh_completion_statuses()
        booking = Booking.query.filter_by(
            id=booking_id, student_id=g.user.id
        ).first_or_404()
        slot = booking.slot
        try:
            db.session.execute(
                update(ExaminationSlot)
                .where(ExaminationSlot.id == slot.id)
                .values(status=ExaminationSlot.status)
            )
            db.session.refresh(slot)
            db.session.refresh(booking)
            if booking.status != "Booked":
                flash("Only an active booking can be cancelled.", "warning")
            elif (not slot.examination.booking_end
                  or datetime.now() >= slot.examination.booking_end):
                flash("The booking cancellation deadline has passed.", "warning")
            else:
                booking.status = "Cancelled"
                db.session.flush()
                db.session.add(BookingHistory(
                    booking=booking,
                    action="Cancelled",
                    slot=slot,
                    details="Student cancelled before the booking deadline.",
                ))
                remaining = db.session.query(func.count(Booking.id)).filter(
                    Booking.slot_id == slot.id,
                    Booking.status == "Booked",
                ).scalar()
                if slot.status == "Full" and remaining < slot.capacity:
                    slot.status = "Available"
                db.session.commit()
                flash("Your booking has been cancelled.", "success")
                return redirect(url_for("student_dashboard"))
            db.session.commit()
        except OperationalError:
            db.session.rollback()
            flash("The booking changed while you were cancelling it. Please try again.", "warning")
        return redirect(url_for("student_dashboard"))

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("error.html", code=403, message="You do not have permission to view this page."), 403

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
