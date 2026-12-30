# pragma: no error-handling - a failed revision has to raise so that Alembic rolls it back
"""[FR-07] v3: move the run results from `tasks.result_json` to the table `task_results`.

`result_json` holds a JSON array with one object per run, whose keys are the columns of
`task_results` without `task_id`. A single object counts as an array of one.

The copies are static SQL, one variant per dialect, so that they also work offline. JSON that
cannot be parsed, or that lacks a required value, makes the statement and so the revision fail.

Citations: SPEC.md:138; SPEC.md:312; SPEC.md:315; SRS.md:118; SAD.md:41; SAD.md:155-160
"""

import sqlalchemy as sa
from alembic import op

revision = "v3_split_results"
down_revision = "v2_tags"

_JSON_TO_ROWS = {
    "sqlite": """
INSERT INTO task_results
    (id, task_id, exit_code, stdout_tail, stderr_tail, duration_ms, finished_at)
SELECT
    json_extract(run.value, '$.id'),
    tasks.id,
    json_extract(run.value, '$.exit_code'),
    json_extract(run.value, '$.stdout_tail'),
    json_extract(run.value, '$.stderr_tail'),
    json_extract(run.value, '$.duration_ms'),
    json_extract(run.value, '$.finished_at')
FROM tasks
CROSS JOIN json_each(
    CASE json_type(tasks.result_json)
        WHEN 'array' THEN tasks.result_json
        ELSE json_array(json(tasks.result_json))
    END
) AS run
WHERE tasks.result_json IS NOT NULL
""",
    "postgresql": """
INSERT INTO task_results
    (id, task_id, exit_code, stdout_tail, stderr_tail, duration_ms, finished_at)
SELECT
    run.value ->> 'id',
    tasks.id,
    CAST(run.value ->> 'exit_code' AS INTEGER),
    run.value ->> 'stdout_tail',
    run.value ->> 'stderr_tail',
    CAST(run.value ->> 'duration_ms' AS INTEGER),
    CAST(run.value ->> 'finished_at' AS TIMESTAMP)
FROM tasks
CROSS JOIN LATERAL jsonb_array_elements(
    CASE jsonb_typeof(CAST(tasks.result_json AS JSONB))
        WHEN 'array' THEN CAST(tasks.result_json AS JSONB)
        ELSE jsonb_build_array(CAST(tasks.result_json AS JSONB))
    END
) AS run(value)
WHERE tasks.result_json IS NOT NULL
""",
}

_ROWS_TO_JSON = {
    "sqlite": """
UPDATE tasks
SET result_json = (
    SELECT json_group_array(json_object(
        'id', task_results.id,
        'exit_code', task_results.exit_code,
        'stdout_tail', task_results.stdout_tail,
        'stderr_tail', task_results.stderr_tail,
        'duration_ms', task_results.duration_ms,
        'finished_at', task_results.finished_at
    ))
    FROM task_results
    WHERE task_results.task_id = tasks.id
)
WHERE tasks.id IN (SELECT task_id FROM task_results)
""",
    "postgresql": """
UPDATE tasks
SET result_json = (
    SELECT CAST(jsonb_agg(jsonb_build_object(
        'id', task_results.id,
        'exit_code', task_results.exit_code,
        'stdout_tail', task_results.stdout_tail,
        'stderr_tail', task_results.stderr_tail,
        'duration_ms', task_results.duration_ms,
        'finished_at', task_results.finished_at
    )) AS TEXT)
    FROM task_results
    WHERE task_results.task_id = tasks.id
)
WHERE tasks.id IN (SELECT task_id FROM task_results)
""",
}


def _execute_for_dialect(statements: dict[str, str]) -> None:
    """[FR-07] Execute the variant of a statement written for the database in use.

    Citations: SPEC.md:138; SAD.md:155-160
    """
    op.execute(statements[op.get_context().dialect.name])


def upgrade() -> None:
    """[FR-07] Create `task_results`, fill it from `result_json`, then remove that column.

    Citations: SPEC.md:138; SPEC.md:312; SPEC.md:315; SRS.md:118; SAD.md:155
    """
    op.create_table(
        "task_results",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("task_id", sa.String(36), sa.ForeignKey("tasks.id"), nullable=False),
        sa.Column("exit_code", sa.Integer()),
        sa.Column("stdout_tail", sa.Text(), nullable=False),
        sa.Column("stderr_tail", sa.Text(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_task_results_task_id", "task_results", ["task_id"])
    _execute_for_dialect(_JSON_TO_ROWS)
    op.drop_column("tasks", "result_json")


def downgrade() -> None:
    """[FR-07] Restore `result_json` with every run of each task, then remove `task_results`.

    A task that has never run gets NULL.

    Citations: SPEC.md:138; SPEC.md:142; SRS.md:118; SAD.md:41; SAD.md:155
    """
    op.add_column("tasks", sa.Column("result_json", sa.Text()))
    _execute_for_dialect(_ROWS_TO_JSON)
    op.drop_table("task_results")
