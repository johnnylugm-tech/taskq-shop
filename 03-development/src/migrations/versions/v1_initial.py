# pragma: no error-handling - a failed revision has to raise so that Alembic rolls it back
"""[FR-07] v1: tasks, API keys and rate buckets.

Citations: SPEC.md:136; SPEC.md:308-309; SPEC.md:313; SPEC.md:315; SRS.md:116; SAD.md:153
"""

import sqlalchemy as sa
from alembic import op

revision = "v1_initial"
down_revision = None


def upgrade() -> None:
    """[FR-07] Create the three tables and the indexes used for pagination.

    Citations: SPEC.md:136; SPEC.md:308-309; SPEC.md:313; SPEC.md:315; SAD.md:153
    """
    op.create_table(
        "tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("command", sa.Text(), nullable=False),
        sa.Column("name", sa.Text()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("result_json", sa.Text()),
    )
    op.create_index("ix_tasks_created_at_id", "tasks", ["created_at", "id"])
    op.create_index("ix_tasks_status_created_at_id", "tasks", ["status", "created_at", "id"])
    op.create_table(
        "api_keys",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("key_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime()),
    )
    op.create_table(
        "rate_buckets",
        sa.Column("key_id", sa.String(36), sa.ForeignKey("api_keys.id"), primary_key=True),
        sa.Column("tokens", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("rejected_total", sa.Integer(), nullable=False),
    )


def downgrade() -> None:
    """[FR-07] Remove the three tables; their indexes go with them.

    Citations: SPEC.md:136; SPEC.md:142; SRS.md:116
    """
    op.drop_table("rate_buckets")
    op.drop_table("api_keys")
    op.drop_table("tasks")
