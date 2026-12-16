"""Separate OCR drafts and temporary page previews from searchable material."""

from alembic import op
import sqlalchemy as sa

revision = "0008_ocr_reviews"
down_revision = "0007_learning_evidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    schema = sa.inspect(op.get_bind())
    if not schema.has_table("ocr_reviews"):
        op.create_table(
            "ocr_reviews",
            sa.Column("material_id", sa.String(32), sa.ForeignKey("materials.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("status", sa.String(16), nullable=False, index=True),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("pages_json", sa.JSON(), nullable=False),
            sa.Column("size_bytes", sa.Integer(), nullable=False),
            sa.Column("error", sa.String(240), nullable=False),
        )
    if not schema.has_table("ocr_previews"):
        op.create_table(
            "ocr_previews",
            sa.Column("material_id", sa.String(32), sa.ForeignKey("ocr_reviews.material_id", ondelete="CASCADE"), primary_key=True),
            sa.Column("page", sa.Integer(), primary_key=True),
            sa.Column("jpeg", sa.LargeBinary(), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("ocr_previews")
    op.drop_table("ocr_reviews")
