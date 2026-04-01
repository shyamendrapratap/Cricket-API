from datetime import datetime, timezone
from extensions import db


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=True, index=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    first_name = db.Column(db.String(80), nullable=True)
    last_name = db.Column(db.String(80), nullable=True)
    slack_recipient = db.Column(db.String(120), nullable=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="employee")
    must_reset_password = db.Column(db.Boolean, nullable=False, default=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    is_archived = db.Column(db.Boolean, nullable=False, default=False)
    archived_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    @property
    def full_name(self):
        name = f"{self.first_name or ''} {self.last_name or ''}".strip()
        return name or self.username or self.email

    @property
    def display_name(self):
        return self.full_name


class Match(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    external_id = db.Column(db.String(64), unique=True, nullable=False, index=True)
    series_name = db.Column(db.String(255), nullable=True)
    match_desc = db.Column(db.String(255), nullable=True)
    team1 = db.Column(db.String(120), nullable=False)
    team2 = db.Column(db.String(120), nullable=False)
    venue = db.Column(db.String(255), nullable=True)
    start_time = db.Column(db.DateTime, nullable=False, index=True)
    status = db.Column(db.String(60), nullable=False, default="upcoming")
    status_text = db.Column(db.String(255), nullable=True)
    winner_team = db.Column(db.String(120), nullable=True)
    is_ipl = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))


class Prediction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    match_id = db.Column(db.Integer, db.ForeignKey("match.id"), nullable=False, index=True)

    predicted_winner = db.Column(db.String(120), nullable=False)
    predicted_top_runs = db.Column(db.String(120), nullable=False)
    predicted_top_wickets = db.Column(db.String(120), nullable=False)
    predicted_mom = db.Column(db.String(120), nullable=False)

    points = db.Column(db.Float, nullable=False, default=0.0)
    scored_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), index=True)

    user = db.relationship("User", backref=db.backref("predictions", lazy=True))
    match = db.relationship("Match", backref=db.backref("predictions", lazy=True))

    __table_args__ = (
        db.UniqueConstraint("user_id", "match_id", name="uq_user_match_prediction"),
    )


class MatchResult(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    match_id = db.Column(db.Integer, db.ForeignKey("match.id"), unique=True, nullable=False, index=True)
    winner = db.Column(db.String(120), nullable=False)
    top_runs = db.Column(db.String(120), nullable=False)
    top_wickets = db.Column(db.String(120), nullable=False)
    man_of_match = db.Column(db.String(120), nullable=False)
    is_finalized = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    match = db.relationship("Match", backref=db.backref("result", uselist=False))
