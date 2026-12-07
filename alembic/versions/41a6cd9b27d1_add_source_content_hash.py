"""Add a source text fingerprint for extraction caching."""
from alembic import op
import sqlalchemy as sa

revision = "41a6cd9b27d1"
down_revision = "77f226fbfa0e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("announcements", sa.Column("source_content_hash", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("announcements", "source_content_hash")
