"""Persist scenario time and observed simulated outcomes only."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ieee_clocks",
        sa.Column("scenario_id", sa.String(64), primary_key=True),
        sa.Column("split", sa.String(4), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("scored_count", sa.Integer(), nullable=False),
        sa.Column("epoch", sa.DateTime(timezone=True), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "ieee_outcomes",
        sa.Column("score_id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
                  sa.ForeignKey("ieee_replay_scores.id"), primary_key=True, autoincrement=False),
        sa.Column("is_fraud", sa.Boolean(), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("label_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("ieee_outcomes")
    op.drop_table("ieee_clocks")
