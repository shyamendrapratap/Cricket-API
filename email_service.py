from datetime import datetime, timezone
from flask import current_app


def send_email(to_email, subject, body):
    """Simple local outbox email sender. Replace with SMTP provider in production."""
    outbox_file = current_app.config["MAIL_OUTBOX_FILE"]
    timestamp = datetime.now(timezone.utc).isoformat()
    payload = (
        f"\n---\n"
        f"time: {timestamp}\n"
        f"from: {current_app.config['MAIL_FROM']}\n"
        f"to: {to_email}\n"
        f"subject: {subject}\n"
        f"body:\n{body}\n"
    )
    with open(outbox_file, "a", encoding="utf-8") as f:
        f.write(payload)

    print(f"[MAIL] {subject} -> {to_email}")
