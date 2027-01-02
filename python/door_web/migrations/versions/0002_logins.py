"""Web logins: a username and password per user, and the login sessions."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.add_column("users", sa.Column("username", sa.String(32)))
    op.add_column("users", sa.Column("password_hash", sa.String(200)))
    op.create_unique_constraint("users_username_key", "users", ["username"])
    op.create_check_constraint("login_has_a_password", "users", "(username IS NULL) = (password_hash IS NULL)")
    op.create_table(
        "login_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("csrf_token", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
