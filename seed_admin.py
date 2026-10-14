
from getpass import getpass

from app import app
from models import db, User


with app.app_context():
    db.create_all()

    existing_admin = User.query.filter_by(role="Admin").first()

    if existing_admin:
        print("An Admin account already exists. No new Admin created.")
        raise SystemExit(0)

    name = input("Admin name: ").strip()
    email = input("Admin email: ").strip().lower()

    if not name or not email:
        print("Name and email are required.")
        raise SystemExit(1)

    if User.query.filter_by(email=email).first():
        print("This email already belongs to another account.")
        raise SystemExit(1)

    password = getpass("Set Admin password (minimum 8 characters): ")
    confirm_password = getpass("Confirm Admin password: ")

    if len(password) < 8:
        print("Password must contain at least 8 characters.")
        raise SystemExit(1)

    if password != confirm_password:
        print("Passwords do not match.")
        raise SystemExit(1)

    admin = User(
        name=name,
        email=email,
        role="Admin",
        is_active=True
    )
    admin.set_password(password)

    db.session.add(admin)
    db.session.commit()

    print("Admin account created successfully.")
    print("Database tables created successfully.")
