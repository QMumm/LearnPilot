"""Persist exam and training generation identities alongside staged jobs."""

from alembic import op
import sqlalchemy as sa

revision = "0006_generation_requests"
down_revision = "0005_study_plan"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("generation_requests"):
        op.create_table(
            "generation_requests",
            sa.Column("subject_id", sa.String(32), sa.ForeignKey("subjects.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("kind", sa.String(24), primary_key=True),
            sa.Column("request_id", sa.String(64), primary_key=True),
            sa.Column("fingerprint", sa.String(64), nullable=False),
            sa.Column("ref_id", sa.String(32), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("generation_requests")
