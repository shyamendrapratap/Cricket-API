import secrets
from datetime import datetime, timezone
from functools import wraps

from flask import current_app, flash, redirect, request, session, url_for
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import db
from models import User
from email_service import send_email


def hash_password(raw_password):
    return generate_password_hash(raw_password)


def verify_password(raw_password, password_hash):
    return check_password_hash(password_hash, raw_password)


def generate_temp_password(length=12):
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789!@#$%"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _generate_internal_email(username):
    base = f"{username.lower()}@users.local"
    if not User.query.filter_by(email=base).first():
        return base

    suffix = 1
    while True:
        candidate = f"{username.lower()}{suffix}@users.local"
        if not User.query.filter_by(email=candidate).first():
            return candidate
        suffix += 1


def get_serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"])


def generate_reset_token(email):
    serializer = get_serializer()
    return serializer.dumps(email, salt=current_app.config["PASSWORD_RESET_SALT"])


def verify_reset_token(token, max_age=3600):
    serializer = get_serializer()
    return serializer.loads(
        token,
        salt=current_app.config["PASSWORD_RESET_SALT"],
        max_age=max_age,
    )


def current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    return db.session.get(User, user_id)


def login_required(view_func):
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        user = current_user()
        if not user:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login", next=request.path))
        if not user.is_active:
            session.clear()
            flash("Your account is inactive.", "danger")
            return redirect(url_for("login"))
        return view_func(*args, **kwargs)

    return wrapper


def role_required(*allowed_roles):
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(*args, **kwargs):
            user = current_user()
            if not user:
                flash("Please log in to continue.", "warning")
                return redirect(url_for("login"))
            if user.role not in allowed_roles:
                flash("You are not allowed to access this page.", "danger")
                return redirect(url_for("dashboard"))
            return view_func(*args, **kwargs)

        return wrapper

    return decorator


def bootstrap_admin():
    admin_email = current_app.config.get("BOOTSTRAP_ADMIN_EMAIL", "admin@crickethub.local")
    existing = User.query.filter_by(email=admin_email).first()
    if existing:
        return

    temp_password = generate_temp_password()
    admin = User(
        username="admin",
        email=admin_email,
        first_name="System",
        last_name="Admin",
        password_hash=hash_password(temp_password),
        role="admin",
        must_reset_password=True,
        is_active=True,
        created_at=datetime.now(timezone.utc),
    )
    db.session.add(admin)
    db.session.commit()

    send_email(
        admin_email,
        "Cricket Hub Admin Account Created",
        (
            "Your admin account is ready.\n"
            f"Email: {admin_email}\n"
            f"Temporary password: {temp_password}\n"
            "Please log in and change your password."
        ),
    )


def create_employee(username, first_name, last_name):
    existing_by_username = User.query.filter_by(username=username).first()
    if existing_by_username:
        raise ValueError("Employee with this username already exists.")

    email = _generate_internal_email(username)

    temp_password = generate_temp_password()
    user = User(
        username=username,
        email=email,
        first_name=first_name,
        last_name=last_name,
        password_hash=hash_password(temp_password),
        role="employee",
        must_reset_password=True,
        is_active=True,
        created_at=datetime.now(timezone.utc),
    )
    db.session.add(user)
    db.session.commit()

    # Admin shares temporary credentials manually; password is never stored in plaintext.
    return user, temp_password


def send_forgot_password_email(email):
    user = User.query.filter_by(email=email, is_active=True).first()
    if not user:
        return

    token = generate_reset_token(email)
    reset_link = f"{current_app.config['APP_BASE_URL']}/reset-password/{token}"
    send_email(
        email,
        "Cricket Hub Password Reset",
        f"Reset your password using this link (valid for 1 hour):\n{reset_link}",
    )


def send_admin_reset_link(user):
    token = generate_reset_token(str(user.id))
    reset_link = f"{current_app.config['APP_BASE_URL']}/reset-password/{token}"
    return reset_link


def reset_password_with_token(token, new_password):
    try:
        user_id = verify_reset_token(token, max_age=3600)
    except (BadSignature, SignatureExpired):
        return False

    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return False

    user = db.session.get(User, user_id)
    if user and not user.is_active:
        return False
    if not user:
        return False

    user.password_hash = hash_password(new_password)
    user.must_reset_password = False
    db.session.commit()
    return True
