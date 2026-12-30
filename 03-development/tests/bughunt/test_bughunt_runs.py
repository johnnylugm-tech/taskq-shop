"""Bug-hunt round 1 repro: cancellation between mark-running and submit.

Findings: taskq_api.service.runner.runs#1, taskq_api.service.runner.runs#2,
service/runner/runs.py#1 (all the same defect in start_run).

run_blocking guarantees the mark-running commit lands even when the caller is
cancelled. If start_run is cancelled at that await, the task is committed RUNNING
but runner.submit never runs, so the run is never tracked in Runner._unfinished and
the shutdown sweep cannot reconcile it: the task is stranded RUNNING forever.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))  # the tests/ root

import asyncio

import pytest
from sqlalchemy import create_engine
from test_fr02 import RunDatabase

from taskq_api.repository.session import open_unit_of_work
from taskq_api.service.dbcall import run_blocking
from taskq_api.service.runner import Runner
from taskq_api.service.runner import runs as runs_service


def test_bughunt_start_run_cancelled_mid_mark_running_is_not_stranded(tmp_path):
    url = f"sqlite:///{tmp_path / 'taskq.db'}"
    db = RunDatabase(url)
    task_id = db.add_task(command="echo hi", status="pending")
    engine = create_engine(url)

    def open_uow():
        return open_unit_of_work(engine)

    runner = Runner(open_uow, 60.0)

    async def scenario():
        with open_unit_of_work(engine) as uow:
            run = asyncio.create_task(runs_service.start_run(uow, runner, task_id))
            # Let start_run reach the run_blocking await, then cancel it there.
            await asyncio.sleep(0)
            run.cancel()
            with pytest.raises(asyncio.CancelledError):
                await run
            # Give the (shielded) claim+submit a bounded chance to register the run.
            for _ in range(200):
                if runner._unfinished:
                    break
                await asyncio.sleep(0.01)
            # A task committed RUNNING must stay reconcilable by the shutdown sweep.
            await run_blocking(runner._mark_unfinished_interrupted)

    try:
        asyncio.run(scenario())
        assert db.task_status(task_id) == "interrupted"
    finally:
        engine.dispose()
        db.engine.dispose()
