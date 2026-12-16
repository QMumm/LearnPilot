"""Personal study goals and chapter progress in each learning database."""

from alembic import op
import sqlalchemy as sa

revision = "0005_study_plan"
down_revision = "0004_report_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    existing = sa.inspect(op.get_bind()).get_table_names()
    if "study_plans" not in existing:
        op.create_table(
            "study_plans",
            sa.Column("subject_id", sa.String(32), sa.ForeignKey("subjects.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("exam_date", sa.Date(), nullable=False),
            sa.Column("daily_minutes", sa.Integer(), nullable=False),
            sa.Column("time_zone", sa.String(80), nullable=False),
            sa.Column("paused", sa.Boolean(), nullable=False),
        )
    if "study_chapters" not in existing:
        op.create_table(
            "study_chapters",
            sa.Column("subject_id", sa.String(32), sa.ForeignKey("study_plans.subject_id", ondelete="CASCADE"), primary_key=True),
            sa.Column("chunk_id", sa.String(32), sa.ForeignKey("material_chunks.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("position", sa.Integer(), nullable=False),
            sa.Column("deferred_until", sa.Date(), nullable=True),
            sa.Column("skipped", sa.Boolean(), nullable=False),
            sa.Column("completed_at", sa.DateTime(), nullable=True),
            sa.Column("minutes", sa.Integer(), nullable=False),
        )
    name = "ix_study_chapters_chunk_id"
    if name not in {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes("study_chapters")}:
        op.create_index(name, "study_chapters", ["chunk_id"])


def downgrade() -> None:
    op.drop_table("study_chapters")
    op.drop_table("study_plans")
