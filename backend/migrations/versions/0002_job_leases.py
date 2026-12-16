"""Add database-backed worker leases to background jobs."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0002_job_leases"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in inspect(bind).get_columns("jobs")}
    if "worker_id" not in columns:
        op.add_column("jobs", sa.Column("worker_id", sa.String(length=96), nullable=False, server_default=""))
    if "heartbeat_at" not in columns:
        op.add_column("jobs", sa.Column("heartbeat_at", sa.DateTime(), nullable=True))
    if "lease_until" not in columns:
        op.add_column("jobs", sa.Column("lease_until", sa.DateTime(), nullable=True))
    indexes = {index["name"] for index in inspect(bind).get_indexes("jobs")}
    if "ix_jobs_worker_id" not in indexes:
        op.create_index("ix_jobs_worker_id", "jobs", ["worker_id"])
    if "ix_jobs_lease_until" not in indexes:
        op.create_index("ix_jobs_lease_until", "jobs", ["lease_until"])


def downgrade() -> None:
    op.drop_index("ix_jobs_lease_until", table_name="jobs")
    op.drop_index("ix_jobs_worker_id", table_name="jobs")
    op.drop_column("jobs", "lease_until")
    op.drop_column("jobs", "heartbeat_at")
    op.drop_column("jobs", "worker_id")
