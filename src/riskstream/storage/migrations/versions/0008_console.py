"""Console control plane, replay membership, session tickets and journal."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    doc = sa.JSON().with_variant(JSONB(), "postgresql")
    ts = sa.DateTime(timezone=True)
    key = sa.String(64)
    op.create_table("console_jobs",
                    sa.Column("id", key, primary_key=True),
                    sa.Column("owner", key, nullable=False),
                    sa.Column("creation_key", key, unique=True, nullable=False),
                    sa.Column("spec", doc, nullable=False),
                    sa.Column("state", sa.String(16), nullable=False),
                    sa.Column("revision", sa.Integer, nullable=False),
                    sa.Column("cursor", sa.Integer, nullable=False),
                    sa.Column("counters", doc, nullable=False),
                    sa.Column("available", ts, nullable=False),
                    sa.Column("updated", ts, nullable=False),
                    sa.Column("lease", sa.String(32)),
                    sa.Column("error", key))
    op.create_index("ix_console_ready", "console_jobs", ["state", "available"])
    op.create_table("console_events",
                    sa.Column("scenario_id", key, primary_key=True),
                    sa.Column("cursor", sa.Integer, primary_key=True),
                    sa.Column("command", key, unique=True),
                    sa.Column("payload", doc, nullable=False))
    op.create_table("console_items",
                    sa.Column("scenario_id", key, primary_key=True),
                    sa.Column("transaction_id", key, primary_key=True),
                    sa.Column("digest", key, nullable=False))
    op.create_table("console_sessions",
                    sa.Column("digest", key, primary_key=True),
                    sa.Column("owner", key, nullable=False),
                    sa.Column("viewer", sa.Boolean, nullable=False),
                    sa.Column("ticket", sa.Boolean, nullable=False),
                    sa.Column("expires", ts, nullable=False))


def downgrade():
    for name in ("console_sessions", "console_items", "console_events", "console_jobs"):
        op.drop_table(name)
