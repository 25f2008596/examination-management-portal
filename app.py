import os
from datetime import datetime
from functools import wraps

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from models import (Assessment, Booking, Course, Examination,
                    ExaminationRubric, ExaminationSlot, ExaminerProfile,
                    User, db)


def create_app(test_config=None):
    app = Flask(__name__)
    os.makedirs(app.instance_path, exist_ok=True)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
        SQLALCHEMY_DATABASE_URI="sqlite:///emp.db",
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        TEMPLATES_AUTO_RELOAD=True,
    )
    if test_config:
        app.config.update(test_config)
    db.init_app(app)

    @app.before_request
    def load_user():
        user_id = session.get("user_id")
        g.user = db.session.get(User, user_id) if user_id else None
        if g.user and not g.user.is_active:
            session.clear()
            g.user = None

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
            if not name or "@" not in email:
                flash("Enter your name and a valid email address.", "danger")
            elif role not in ("Student", "Examiner"):
                flash("Choose Student or Examiner registration.", "danger")
            elif len(password) < 8:
                flash("Password must contain at least 8 characters.", "danger")
            elif User.query.filter_by(email=email).first():
                flash("An account with that email already exists.", "danger")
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
            editing = Course.query.get_or_404(edit_id)
        if request.method == "POST":
            course_id = request.form.get("course_id", type=int)
            course = Course.query.get_or_404(course_id) if course_id else Course()
            code = request.form.get("course_code", "").strip().upper()
            name = request.form.get("course_name", "").strip()
            duplicate = Course.query.filter(Course.course_code == code, Course.id != (course.id or 0)).first()
            if not code or not name or duplicate:
                flash("Course code and name are required; course codes must be unique.", "danger")
            else:
                course.course_code, course.course_name = code, name
                course.description = request.form.get("description", "").strip()
                course.status = request.form.get("status", "Active")
                db.session.add(course)
                db.session.commit()
                flash("Course saved.", "success")
                return redirect(url_for("courses"))
        return render_template("courses.html", courses=Course.query.order_by(Course.course_code).all(), editing=editing)

    @app.route("/admin/courses/<int:course_id>/delete", methods=["POST"])
    @roles_required("Admin")
    def delete_course(course_id):
        course = Course.query.get_or_404(course_id)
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
        editing = Examination.query.get_or_404(request.args.get("edit", type=int)) if request.args.get("edit", type=int) else None
        if request.method == "POST":
            exam_id = request.form.get("exam_id", type=int)
            exam = Examination.query.get_or_404(exam_id) if exam_id else Examination()
            try:
                exam.course_id = request.form.get("course_id", type=int)
                exam.name = request.form.get("name", "").strip()
                exam.examination_type = request.form.get("examination_type", "")
                exam.duration_minutes = request.form.get("duration_minutes", type=int)
                exam.maximum_marks = request.form.get("maximum_marks", type=int)
                exam.status = request.form.get("status", "Draft")
                exam.slot_creation_start = parse_datetime(request.form.get("slot_creation_start"))
                exam.slot_creation_end = parse_datetime(request.form.get("slot_creation_end"))
                exam.booking_start = parse_datetime(request.form.get("booking_start"))
                exam.booking_end = parse_datetime(request.form.get("booking_end"))
                if not exam.course_id or not exam.name or exam.duration_minutes <= 0 or exam.maximum_marks <= 0:
                    raise ValueError("Course, name, positive duration and positive maximum marks are required.")
                for start, end, label in ((exam.slot_creation_start, exam.slot_creation_end, "Slot creation"), (exam.booking_start, exam.booking_end, "Booking")):
                    if start and end and start >= end:
                        raise ValueError(label + " start must be before its end.")
                db.session.add(exam)
                db.session.commit()
                flash("Examination saved.", "success")
                return redirect(url_for("examinations"))
            except (ValueError, TypeError) as exc:
                db.session.rollback()
                flash(str(exc) or "Enter valid examination details.", "danger")
        return render_template("examinations.html", examinations=Examination.query.order_by(Examination.id.desc()).all(), courses=Course.query.order_by(Course.course_code).all(), editing=editing, types=["Viva", "Practical", "Project Demo", "Assessment"], statuses=["Draft", "Slot Creation", "Booking Open", "Closed", "Completed"])

    @app.route("/admin/examinations/<int:exam_id>/delete", methods=["POST"])
    @roles_required("Admin")
    def delete_examination(exam_id):
        exam = Examination.query.get_or_404(exam_id)
        if exam.slots or exam.rubrics:
            flash("This examination has slots or rubrics. Preserve its history and close it instead of deleting it.", "warning")
        else:
            db.session.delete(exam)
            db.session.commit()
            flash("Examination deleted.", "success")
        return redirect(url_for("examinations"))

    @app.route("/admin/examinations/<int:exam_id>/rubrics", methods=["GET", "POST"])
    @roles_required("Admin")
    def rubrics(exam_id):
        exam = Examination.query.get_or_404(exam_id)
        editing = ExaminationRubric.query.get_or_404(request.args.get("edit", type=int)) if request.args.get("edit", type=int) else None
        if request.method == "POST":
            criterion = request.form.get("criterion_name", "").strip()
            try:
                maximum = float(request.form.get("maximum_marks", ""))
                weightage = float(request.form.get("weightage", ""))
                if not criterion or maximum <= 0 or weightage <= 0:
                    raise ValueError()
                rubric_id = request.form.get("rubric_id", type=int)
                if rubric_id:
                    rubric = ExaminationRubric.query.get_or_404(rubric_id)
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
                flash("Enter a criterion and positive maximum marks and weightage.", "danger")
        return render_template("rubrics.html", exam=exam, editing=editing)

    @app.route("/admin/rubrics/<int:rubric_id>/delete", methods=["POST"])
    @roles_required("Admin")
    def delete_rubric(rubric_id):
        rubric = ExaminationRubric.query.get_or_404(rubric_id)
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
        if not name or "@" not in email or len(password) < 8:
            flash("Enter a name, valid email and password of at least 8 characters.", "danger")
        elif User.query.filter_by(email=email).first():
            flash("An account with that email already exists.", "danger")
        else:
            user = User(name=name, email=email, role="Examiner", is_active=True)
            user.set_password(password)
            db.session.add(user)
            db.session.add(ExaminerProfile(user=user,
                department=request.form.get("department", "").strip() or None,
                status="Pending"))
            db.session.commit()
            flash("Examiner added. Approve the account to grant dashboard access.", "success")
        return redirect(url_for("examiners"))

    @app.route("/admin/examiners/<int:profile_id>/<action>", methods=["POST"])
    @roles_required("Admin")
    def examiner_action(profile_id, action):
        profile = ExaminerProfile.query.get_or_404(profile_id)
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
        search = request.args.get("q", "").strip()
        students = User.query.filter_by(role="Student")
        exams = Examination.query
        bookings = Booking.query.join(User, Booking.student_id == User.id)
        if search:
            students = students.filter((User.name.ilike("%" + search + "%")) | (User.email.ilike("%" + search + "%")) | (User.id == int(search) if search.isdigit() else False))
            exams = exams.filter((Examination.name.ilike("%" + search + "%")) | (Examination.id == int(search) if search.isdigit() else False))
            bookings = bookings.filter((User.name.ilike("%" + search + "%")) | (Booking.id == int(search) if search.isdigit() else False))
        return render_template("records.html", students=students.all(), examinations=exams.all(), slots=ExaminationSlot.query.order_by(ExaminationSlot.slot_date).all(), bookings=bookings.order_by(Booking.id.desc()).all(), examiners=ExaminerProfile.query.filter_by(status="Approved").all())

    @app.route("/admin/bookings/<int:booking_id>/reschedule", methods=["POST"])
    @roles_required("Admin")
    def reschedule_booking(booking_id):
        booking = Booking.query.get_or_404(booking_id)
        slot = ExaminationSlot.query.get_or_404(request.form.get("slot_id", type=int))
        if slot.examination_id != booking.slot.examination_id or slot.status in ("Cancelled", "Completed") or slot.available_seats <= 0:
            flash("Choose an available slot for the same examination.", "danger")
        else:
            booking.slot_id = slot.id
            db.session.commit()
            flash("Booking rescheduled.", "success")
        return redirect(url_for("records"))

    @app.route("/admin/slots/<int:slot_id>/examiner", methods=["POST"])
    @roles_required("Admin")
    def change_slot_examiner(slot_id):
        slot = ExaminationSlot.query.get_or_404(slot_id)
        profile = ExaminerProfile.query.get_or_404(request.form.get("examiner_id", type=int))
        if profile.status != "Approved":
            flash("Only an approved examiner can be assigned.", "danger")
        else:
            slot.examiner_id = profile.id
            db.session.commit()
            flash("Slot examiner assignment updated.", "success")
        return redirect(url_for("records"))

    @app.route("/examiner")
    @roles_required("Examiner")
    def examiner_dashboard():
        profile = g.user.examiner_profile
        slots = ExaminationSlot.query.filter_by(examiner_id=profile.id).order_by(ExaminationSlot.slot_date).all()
        bookings = Booking.query.join(ExaminationSlot).filter(ExaminationSlot.examiner_id == profile.id).all()
        return render_template("role_dashboard.html", title="Examiner dashboard", slots=slots, bookings=bookings, counts={"Assigned examinations": len(set(s.examination_id for s in slots)), "Created slots": len(slots), "Students booked": len([b for b in bookings if b.status == "Booked"]), "Pending evaluations": sum(1 for b in bookings if not b.assessment or b.assessment.status == "Pending")})

    @app.route("/student")
    @roles_required("Student")
    def student_dashboard():
        bookings = Booking.query.filter_by(student_id=g.user.id).order_by(Booking.booking_date.desc()).all()
        return render_template("role_dashboard.html", title="Student dashboard", slots=[], bookings=bookings, counts={"Available examinations": Examination.query.filter_by(status="Booking Open").count(), "My bookings": len(bookings), "Upcoming examinations": sum(1 for b in bookings if b.status == "Booked"), "Published results": sum(1 for b in bookings if b.assessment and b.assessment.status == "Published")})

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("error.html", code=403, message="You do not have permission to view this page."), 403

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
