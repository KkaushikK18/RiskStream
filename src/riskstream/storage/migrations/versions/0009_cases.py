"""Named analyst permission and append-only investigation history."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("console_sessions", sa.Column("analyst", sa.String(64)))
    op.create_table(
        "case_events",
        sa.Column("scenario_id", sa.String(64), primary_key=True),
        sa.Column("transaction_id", sa.String(64), primary_key=True),
        sa.Column("revision", sa.Integer, primary_key=True),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("assignee", sa.String(64)),
        sa.Column("resolution", sa.String(16)),
        sa.Column("note", sa.String(1000), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("case_events")
    op.drop_column("console_sessions", "analyst")
