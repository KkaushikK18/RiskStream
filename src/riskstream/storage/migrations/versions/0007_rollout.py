"""Separate per-dataset rollout generations from baseline startup records."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("model_deployments", sa.Column("rollout_dataset", sa.String(16)))
    op.add_column("model_deployments", sa.Column("rollout", sa.JSON().with_variant(JSONB(), "postgresql")))


def downgrade():
    op.drop_column("model_deployments", "rollout")
    op.drop_column("model_deployments", "rollout_dataset")
