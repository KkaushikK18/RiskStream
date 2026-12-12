"""Keep the ordered score IDs verified by each scenario clock."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ieee_replay_scores", sa.Column("review_limit", sa.Float()))
    op.add_column("ieee_clocks", sa.Column("score_ids", sa.JSON().with_variant(JSONB(), "postgresql")))


def downgrade():
    op.drop_column("ieee_replay_scores", "review_limit")
    op.drop_column("ieee_clocks", "score_ids")
