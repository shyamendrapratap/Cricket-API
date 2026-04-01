# Security and Compliance Notes

## Scope
This project does not process payment card data and is not intended to be a PCI DSS processing environment.

## Sensitive Data Handling
- Do not commit runtime logs, local databases, PID files, or environment files.
- Use `.env` for local secrets and keep it out of git.
- `logs/sent_emails.log` can contain password reset links and temporary credentials in local/dev mode.

## Recommended Production Controls
- Set strong values for `SECRET_KEY` and `PASSWORD_RESET_SALT`.
- Set `SESSION_COOKIE_SECURE=true` behind HTTPS.
- Restrict host binding and reverse-proxy access.
- Rotate local logs and avoid storing reset links longer than required.
- Use an actual SMTP provider and avoid local file outbox in production.

## Reporting
If you discover a security issue, report it privately to the maintainer before public disclosure.
