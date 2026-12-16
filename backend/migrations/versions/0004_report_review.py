"""Persist private question flags and manual grade revisions."""

from alembic import op
import sqlalchemy as sa

revision = "0004_report_review"
down_revision = "0003_extraction_report"
branch_labels = None
depends_on = None


def _references():
    return (
        sa.Column("attempt_id", sa.String(32), sa.ForeignKey("exam_attempts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("question_id", sa.String(32), sa.ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True),
    )


def upgrade() -> None:
    # 0001 uses current metadata on fresh installations.
    existing = sa.inspect(op.get_bind()).get_table_names()
    if "source_span_json" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("questions")}:
        op.add_column("questions", sa.Column("source_span_json", sa.JSON(), nullable=True))
    if "question_issues" not in existing:
        op.create_table(
            "question_issues", *_references(),
            sa.Column("category", sa.String(24), nullable=False),
            sa.Column("note", sa.String(500), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )
    if "grade_revisions" not in existing:
        op.create_table(
            "grade_revisions", *_references(),
            sa.Column("revision", sa.Integer(), primary_key=True),
            sa.Column("previous_score", sa.Float(), nullable=True),
            sa.Column("previous_source", sa.String(16), nullable=False),
            sa.Column("previous_pending", sa.Boolean(), nullable=False),
            sa.Column("score", sa.Float(), nullable=False),
            sa.Column("reason", sa.String(500), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
    for table in ("question_issues", "grade_revisions"):
        name = f"ix_{table}_question_id"
        if name not in {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}:
            op.create_index(name, table, ["question_id"])


def downgrade() -> None:
    op.drop_table("grade_revisions")
    op.drop_table("question_issues")
    op.drop_column("questions", "source_span_json")
