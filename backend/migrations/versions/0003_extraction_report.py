"""Keep material extraction coverage and fallback results across restarts."""

from alembic import op
import sqlalchemy as sa

revision = "0003_extraction_report"
down_revision = "0002_job_leases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Baseline creates fresh databases from current metadata; older databases
    # need the explicit column addition. Existing rows have unknown coverage.
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("materials")}
    if "extraction_report_json" not in columns:
        op.add_column("materials", sa.Column("extraction_report_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("materials", "extraction_report_json")
