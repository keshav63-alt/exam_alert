"""Require explicit fresh verification before queued registration alerts send."""
from alembic import op
import sqlalchemy as sa

revision = "2c52ea1300ad"
down_revision = "41a6cd9b27d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "announcements",
        sa.Column("alert_eligible", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("announcements", "alert_eligible")
