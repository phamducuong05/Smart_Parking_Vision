"""create parking_sessions and parking_events tables

Revision ID: 9a4f31c2e7b1
Revises:
Create Date: 2026-12-19 08:30:00.000000+00:00

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9a4f31c2e7b1"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "parking_sessions",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), autoincrement=True, nullable=False),
        sa.Column("session_code", sa.String(length=32), nullable=False),
        sa.Column("slot", sa.SmallInteger(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("arrived_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_seconds", sa.Integer(), server_default="0", nullable=False),
        sa.Column("duration_seconds", sa.Integer(), server_default="0", nullable=False),
        sa.Column("end_reason", sa.String(length=32), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.CheckConstraint("slot >= 1 AND slot <= 4", name=op.f("ck_parking_sessions_slot_range")),
        sa.CheckConstraint(
            "status IN ('parked', 'paused', 'completed')",
            name=op.f("ck_parking_sessions_status_valid"),
        ),
        sa.CheckConstraint(
            "end_reason IS NULL OR end_reason IN ("
            "'normal_departure', 'system_shutdown', 'crash_recovery', "
            "'camera_lost_timeout', 'camera_lost_left')",
            name=op.f("ck_parking_sessions_end_reason_valid"),
        ),
        sa.CheckConstraint("paused_seconds >= 0", name=op.f("ck_parking_sessions_paused_seconds_non_negative")),
        sa.CheckConstraint("duration_seconds >= 0", name=op.f("ck_parking_sessions_duration_seconds_non_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_parking_sessions")),
        sa.UniqueConstraint("session_code", name=op.f("uq_parking_sessions_session_code")),
    )
    op.create_index("ix_parking_sessions_slot_status", "parking_sessions", ["slot", "status"], unique=False)
    op.create_index("ix_parking_sessions_status", "parking_sessions", ["status"], unique=False)
    op.create_index("ix_parking_sessions_arrived_at", "parking_sessions", ["arrived_at"], unique=False)

    op.create_table(
        "parking_events",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), autoincrement=True, nullable=False),
        sa.Column("session_id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=True),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("slot", sa.SmallInteger(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["parking_sessions.id"],
            name=op.f("fk_parking_events_session_id_parking_sessions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_parking_events")),
    )
    op.create_index("ix_parking_events_occurred_at", "parking_events", ["occurred_at"], unique=False)
    op.create_index("ix_parking_events_event_type", "parking_events", ["event_type"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_parking_events_event_type", table_name="parking_events")
    op.drop_index("ix_parking_events_occurred_at", table_name="parking_events")
    op.drop_table("parking_events")

    op.drop_index("ix_parking_sessions_arrived_at", table_name="parking_sessions")
    op.drop_index("ix_parking_sessions_status", table_name="parking_sessions")
    op.drop_index("ix_parking_sessions_slot_status", table_name="parking_sessions")
    op.drop_table("parking_sessions")
