"""The users table of PR #34 (saved users and their PINs)."""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(40), nullable=False, unique=True),
        sa.Column("role", sa.Enum("admin", "standard", name="user_role"), nullable=False),
        sa.Column("pin", sa.Integer, unique=True),
        sa.Column("slot", sa.Integer, unique=True),
        sa.CheckConstraint("pin BETWEEN 0 AND 9999", name="pin_in_range"),
        sa.CheckConstraint("slot BETWEEN 0 AND 7", name="slot_in_range"),
        sa.CheckConstraint("(pin IS NULL) = (slot IS NULL)", name="pin_has_a_slot"),
    )
