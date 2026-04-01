import os


def _env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-me")
    DEBUG = _env_bool("DEBUG", False)
    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", "sqlite:///cricket_game.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    PASSWORD_RESET_SALT = os.getenv("PASSWORD_RESET_SALT", "password-reset")
    APP_BASE_URL = os.getenv("APP_BASE_URL", "http://127.0.0.1:5000")
    HOST = os.getenv("HOST", "127.0.0.1")
    PORT = int(os.getenv("PORT", "5000"))
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", False)
    SESSION_COOKIE_NAME = os.getenv("SESSION_COOKIE_NAME", "cricket_hub_session")
    MAIL_FROM = os.getenv("MAIL_FROM", "no-reply@crickethub.local")
    MAIL_OUTBOX_FILE = os.getenv("MAIL_OUTBOX_FILE", "logs/sent_emails.log")
    # External sync throttling to reduce upstream API load and avoid rate limiting.
    IPL_FULL_SYNC_INTERVAL_SECONDS = int(os.getenv("IPL_FULL_SYNC_INTERVAL_SECONDS", "1800"))
    IPL_LIVE_SYNC_INTERVAL_SECONDS = int(os.getenv("IPL_LIVE_SYNC_INTERVAL_SECONDS", "900"))
    IPL_WINNER_SYNC_INTERVAL_SECONDS = int(os.getenv("IPL_WINNER_SYNC_INTERVAL_SECONDS", "900"))
    MAINTENANCE_ENABLED = os.getenv("MAINTENANCE_ENABLED", "false").lower() == "true"
    MAINTENANCE_START_IST = os.getenv("MAINTENANCE_START_IST", "01:30")
    MAINTENANCE_END_IST = os.getenv("MAINTENANCE_END_IST", "05:30")
    LOGIN_MAX_ATTEMPTS = int(os.getenv("LOGIN_MAX_ATTEMPTS", "5"))
    LOGIN_LOCKOUT_SECONDS = int(os.getenv("LOGIN_LOCKOUT_SECONDS", "600"))
