"""Keep actual solution display and training answer times. No inferred history."""

from alembic import op
import sqlalchemy as sa

revision = "0007_learning_evidence"
down_revision = "0006_generation_requests"
branch_labels = None
depends_on = None

_COLUMNS = (("questions", "solution_shown_at"), ("training_items", "answered_at"))


def upgrade() -> None:
    schema = sa.inspect(op.get_bind())
    for table, name in _COLUMNS:
        if name not in {col["name"] for col in schema.get_columns(table)}:
            op.add_column(table, sa.Column(name, sa.DateTime(), nullable=True))


def downgrade() -> None:
    for table, name in _COLUMNS:
        op.drop_column(table, name)
