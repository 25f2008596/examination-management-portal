
from datetime import datetime

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import CheckConstraint, UniqueConstraint
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()

examination_assignments = db.Table(
    "examination_assignments",
    db.Column(
        "examination_id",
        db.Integer,
        db.ForeignKey("examinations.id"),
        primary_key=True,
    ),
    db.Column(
        "examiner_id",
        db.Integer,
        db.ForeignKey("examiner_profiles.id"),
        primary_key=True,
    ),
)


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "role IN ('Admin', 'Examiner', 'Student')",
            name="ck_users_role"
        ),
    )

    examiner_profile = db.relationship(
        "ExaminerProfile",
        back_populates="user",
        uselist=False
    )

    bookings = db.relationship(
        "Booking",
        back_populates="student",
        foreign_keys="Booking.student_id"
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Course(db.Model):
    __tablename__ = "courses"

    id = db.Column(db.Integer, primary_key=True)
    course_code = db.Column(db.String(30), unique=True, nullable=False)
    course_name = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text)
    status = db.Column(db.String(20), default="Active", nullable=False)

    examinations = db.relationship(
        "Examination",
        back_populates="course"
    )


class Examination(db.Model):
    __tablename__ = "examinations"

    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(
        db.Integer,
        db.ForeignKey("courses.id"),
        nullable=False
    )
    name = db.Column(db.String(150), nullable=False)
    examination_type = db.Column(db.String(30), nullable=False)
    duration_minutes = db.Column(db.Integer, nullable=False)
    maximum_marks = db.Column(db.Integer, nullable=False)

    slot_creation_start = db.Column(db.DateTime)
    slot_creation_end = db.Column(db.DateTime)
    booking_start = db.Column(db.DateTime)
    booking_end = db.Column(db.DateTime)

    status = db.Column(db.String(30), default="Draft", nullable=False)

    __table_args__ = (
        CheckConstraint(
            "examination_type IN "
            "('Viva', 'Practical', 'Project Demo', 'Assessment')",
            name="ck_examination_type"
        ),
        CheckConstraint(
            "status IN "
            "('Draft', 'Slot Creation', 'Booking Open', "
            "'Closed', 'Completed')",
            name="ck_examination_status"
        ),
    )

    course = db.relationship(
        "Course",
        back_populates="examinations"
    )

    rubrics = db.relationship(
        "ExaminationRubric",
        back_populates="examination"
    )

    slots = db.relationship(
        "ExaminationSlot",
        back_populates="examination"
    )

    assigned_examiners = db.relationship(
        "ExaminerProfile",
        secondary=examination_assignments,
        back_populates="assigned_examinations",
    )
    status_history = db.relationship(
        "ExaminationStatusHistory",
        back_populates="examination",
        cascade="all, delete-orphan",
        order_by="ExaminationStatusHistory.changed_at",
    )


class ExaminationStatusHistory(db.Model):
    """Audit trail for Admin and automatic examination status transitions."""

    __tablename__ = "examination_status_history"

    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer,
        db.ForeignKey("examinations.id"),
        nullable=False,
        index=True,
    )
    previous_status = db.Column(db.String(30))
    new_status = db.Column(db.String(30), nullable=False)
    changed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    changed_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    details = db.Column(db.String(300))

    examination = db.relationship("Examination", back_populates="status_history")
    changed_by = db.relationship("User")


class ExaminationRubric(db.Model):
    __tablename__ = "examination_rubrics"

    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer,
        db.ForeignKey("examinations.id"),
        nullable=False
    )
    criterion_name = db.Column(db.String(150), nullable=False)
    maximum_marks = db.Column(db.Float, nullable=False)
    weightage = db.Column(db.Float, nullable=False)
    description = db.Column(db.Text)

    __table_args__ = (
        UniqueConstraint(
            "examination_id",
            "criterion_name",
            name="uq_exam_rubric_criterion"
        ),
    )

    examination = db.relationship(
        "Examination",
        back_populates="rubrics"
    )
    scores = db.relationship("RubricScore", back_populates="rubric")

class ExaminerProfile(db.Model):
    __tablename__ = "examiner_profiles"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        unique=True,
        nullable=False
    )
    contact_details = db.Column(db.String(100))
    department = db.Column(db.String(100))
    status = db.Column(db.String(20), default="Pending", nullable=False)

    __table_args__ = (
        CheckConstraint(
            "status IN ('Pending', 'Approved', 'Deactivated')",
            name="ck_examiner_status"
        ),
    )

    user = db.relationship(
        "User",
        back_populates="examiner_profile"
    )

    slots = db.relationship(
        "ExaminationSlot",
        back_populates="examiner"
    )
    assessments = db.relationship("Assessment", back_populates="examiner")
    assigned_examinations = db.relationship(
        "Examination",
        secondary=examination_assignments,
        back_populates="assigned_examiners",
    )

class ExaminationSlot(db.Model):
    __tablename__ = "examination_slots"

    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer,
        db.ForeignKey("examinations.id"),
        nullable=False
    )
    examiner_id = db.Column(
        db.Integer,
        db.ForeignKey("examiner_profiles.id"),
        nullable=False
    )

    slot_date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    capacity = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), default="Available", nullable=False)

    __table_args__ = (
        CheckConstraint("capacity > 0", name="ck_slot_capacity"),
        CheckConstraint(
            "status IN ('Available', 'Full', 'Cancelled', 'Completed')",
            name="ck_slot_status"
        ),
        UniqueConstraint(
            "examination_id",
            "examiner_id",
            "slot_date",
            "start_time",
            name="uq_examiner_slot_start"
        ),
    )

    examination = db.relationship(
        "Examination",
        back_populates="slots"
    )

    examiner = db.relationship(
        "ExaminerProfile",
        back_populates="slots"
    )

    bookings = db.relationship(
        "Booking",
        back_populates="slot"
    )
    assignment_history = db.relationship(
        "SlotAssignmentHistory",
        back_populates="slot",
        cascade="all, delete-orphan",
        order_by="SlotAssignmentHistory.changed_at",
    )

    @property
    def available_seats(self):
        booked_count = sum(
            1 for booking in self.bookings
            if booking.status == "Booked"
        )
        return max(self.capacity - booked_count, 0)


class Booking(db.Model):
    __tablename__ = "bookings"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )
    slot_id = db.Column(
        db.Integer,
        db.ForeignKey("examination_slots.id"),
        nullable=False
    )
    booking_date = db.Column(db.DateTime, default=datetime.utcnow)
    status = db.Column(db.String(20), default="Booked", nullable=False)

    __table_args__ = (
        CheckConstraint(
            "status IN ('Booked', 'Cancelled', 'Completed')",
            name="ck_booking_status"
        ),
    )

    student = db.relationship(
        "User",
        back_populates="bookings",
        foreign_keys=[student_id]
    )

    slot = db.relationship(
        "ExaminationSlot",
        back_populates="bookings"
    )
    assessment = db.relationship(
        "Assessment",
        back_populates="booking",
        uselist=False,
    )
    history_entries = db.relationship(
        "BookingHistory",
        back_populates="booking",
        cascade="all, delete-orphan",
        order_by="BookingHistory.event_at",
    )


class BookingHistory(db.Model):
    """Append-only record of booking lifecycle and rescheduling events."""

    __tablename__ = "booking_history"

    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(
        db.Integer,
        db.ForeignKey("bookings.id"),
        nullable=False,
        index=True,
    )
    action = db.Column(db.String(20), nullable=False)
    slot_id = db.Column(db.Integer, db.ForeignKey("examination_slots.id"))
    previous_slot_id = db.Column(db.Integer, db.ForeignKey("examination_slots.id"))
    event_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    details = db.Column(db.String(300))

    booking = db.relationship("Booking", back_populates="history_entries")
    slot = db.relationship("ExaminationSlot", foreign_keys=[slot_id])
    previous_slot = db.relationship("ExaminationSlot", foreign_keys=[previous_slot_id])


class SlotAssignmentHistory(db.Model):
    """Audit trail for Admin changes to an examination slot's examiner."""

    __tablename__ = "slot_assignment_history"

    id = db.Column(db.Integer, primary_key=True)
    slot_id = db.Column(
        db.Integer,
        db.ForeignKey("examination_slots.id"),
        nullable=False,
        index=True,
    )
    previous_examiner_id = db.Column(
        db.Integer, db.ForeignKey("examiner_profiles.id"), nullable=False
    )
    new_examiner_id = db.Column(
        db.Integer, db.ForeignKey("examiner_profiles.id"), nullable=False
    )
    changed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    changed_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    details = db.Column(db.String(300))

    slot = db.relationship("ExaminationSlot", back_populates="assignment_history")
    previous_examiner = db.relationship(
        "ExaminerProfile", foreign_keys=[previous_examiner_id]
    )
    new_examiner = db.relationship(
        "ExaminerProfile", foreign_keys=[new_examiner_id]
    )
    changed_by = db.relationship("User", foreign_keys=[changed_by_id])


class Assessment(db.Model):
    __tablename__ = "assessments"

    id = db.Column(db.Integer, primary_key=True)

    booking_id = db.Column(
        db.Integer,
        db.ForeignKey("bookings.id"),
        unique=True,
        nullable=False
    )

    examiner_id = db.Column(
        db.Integer,
        db.ForeignKey("examiner_profiles.id"),
        nullable=False
    )

    total_marks = db.Column(db.Float, default=0.0)
    remarks = db.Column(db.Text)
    status = db.Column(db.String(20), default="Pending")
    evaluated_at = db.Column(db.DateTime)

    booking = db.relationship(
        "Booking",
        back_populates="assessment"
    )

    examiner = db.relationship(
        "ExaminerProfile",
        back_populates="assessments"
    )

    rubric_scores = db.relationship(
        "RubricScore",
        back_populates="assessment",
        cascade="all, delete-orphan"
    )
    revisions = db.relationship(
        "AssessmentRevision",
        back_populates="assessment",
        cascade="all, delete-orphan",
        order_by="AssessmentRevision.recorded_at",
    )


class AssessmentRevision(db.Model):
    """Snapshot of a published evaluation before it is edited."""

    __tablename__ = "assessment_revisions"

    id = db.Column(db.Integer, primary_key=True)
    assessment_id = db.Column(
        db.Integer,
        db.ForeignKey("assessments.id"),
        nullable=False,
        index=True,
    )
    examiner_id = db.Column(db.Integer, db.ForeignKey("examiner_profiles.id"))
    total_marks = db.Column(db.Float, nullable=False)
    remarks = db.Column(db.Text)
    rubric_scores = db.Column(db.Text, nullable=False, default="[]")
    evaluated_at = db.Column(db.DateTime)
    recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    assessment = db.relationship("Assessment", back_populates="revisions")
    examiner = db.relationship("ExaminerProfile")


class RubricScore(db.Model):
    __tablename__ = "rubric_scores"

    id = db.Column(db.Integer, primary_key=True)

    assessment_id = db.Column(
        db.Integer,
        db.ForeignKey("assessments.id"),
        nullable=False
    )

    rubric_id = db.Column(
        db.Integer,
        db.ForeignKey("examination_rubrics.id"),
        nullable=False
    )

    marks_awarded = db.Column(db.Float, nullable=False)

    __table_args__ = (
        db.UniqueConstraint(
            "assessment_id",
            "rubric_id",
            name="uq_assessment_rubric"
        ),
    )

    assessment = db.relationship(
        "Assessment",
        back_populates="rubric_scores"
    )

    rubric = db.relationship(
        "ExaminationRubric",
        back_populates="scores"
    )
