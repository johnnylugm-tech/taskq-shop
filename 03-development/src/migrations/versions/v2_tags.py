# pragma: no error-handling - a failed revision has to raise so that Alembic rolls it back
"""[FR-07] v2: tags, and unique task names.

Citations: SPEC.md:137; SPEC.md:310-311; SRS.md:117; SAD.md:154
"""

import sqlalchemy as sa
from alembic import op

revision = "v2_tags"
down_revision = "v1_initial"


def upgrade() -> None:
    """[FR-07] Create the tag tables and the unique index, which admits any number of NULLs.

    Citations: SPEC.md:137; SPEC.md:310-311; SAD.md:154
    """
    op.create_table(
        "tags",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("label", sa.Text(), nullable=False),
    )
    op.create_table(
        "task_tags",
        sa.Column("task_id", sa.String(36), sa.ForeignKey("tasks.id"), primary_key=True),
        sa.Column("tag_id", sa.Integer(), sa.ForeignKey("tags.id"), primary_key=True),
    )
    op.create_index("uq_tasks_name", "tasks", ["name"], unique=True)


def downgrade() -> None:
    """[FR-07] Remove the index and the tag tables; the v1 data stays as it is.

    Citations: SPEC.md:137; SPEC.md:142; SRS.md:117
    """
    op.drop_index("uq_tasks_name", table_name="tasks")
    op.drop_table("task_tags")
    op.drop_table("tags")
