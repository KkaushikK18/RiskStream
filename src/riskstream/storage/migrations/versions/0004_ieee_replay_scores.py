"""Isolate historical IEEE events from PaySim account history."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    document = sa.JSON().with_variant(JSONB(), "postgresql")
    op.create_table(
        "ieee_replay_scores",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True),
        sa.Column("scenario_id", sa.String(64), nullable=False),
        sa.Column("transaction_id", sa.String(64), nullable=False),
        sa.Column("event_time_s", sa.BigInteger(), nullable=False),
        sa.Column("amount", sa.Numeric(), nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column("fields", document, nullable=False),
        sa.Column("features", document, nullable=False),
        sa.Column("result", document, nullable=False),
        sa.Column("submitted_by", sa.String(128), nullable=False),
        sa.UniqueConstraint("scenario_id", "transaction_id", name="uq_ieee_scenario_transaction"),
        sa.CheckConstraint("amount > 0", name="ck_ieee_positive_amount"),
    )
    op.create_index("ix_ieee_scenario_id", "ieee_replay_scores", ["scenario_id", "id"])


def downgrade() -> None:
    op.drop_table("ieee_replay_scores")
