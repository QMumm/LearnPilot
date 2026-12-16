"""Baseline the existing LearnPilot schema.

The first release used SQLAlchemy ``create_all`` without a schema version.
This migration deliberately delegates fresh database creation to the model
metadata, while existing databases are stamped to this revision by the
application bootstrap before ``upgrade head`` runs. Future schema changes must
use normal, explicit Alembic revisions.
"""

from alembic import op

from app.db import Base
from app import models  # noqa: F401  (register all model tables)

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
