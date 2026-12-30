"""Bug-hunt round 1 repro: a run whose result cannot be recorded stays RUNNING.

Finding: service/runner#1.

When _record fails (here: a transient INSERT fault on task_results), the worker's
`except Exception` branch only logs the error. The task is left RUNNING and its
_unfinished entry leaks until a clean shutdown, so a client polling the task sees
RUNNING for the whole process lifetime. The worker must instead reconcile the run
to a terminal status without waiting for shutdown.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))  # the tests/ root

import asyncio

from sqlalchemy import create_engine
from test_fr02 import RunDatabase

from taskq_api.repository.session import open_unit_of_work
from taskq_api.service.runner import Runner

_DEADLINE_S = 10.0


def test_bughunt_unrecordable_run_does_not_stay_running(tmp_path, caplog):
    url = f"sqlite:///{tmp_path / 'taskq.db'}"
    db = RunDatabase(url)
    db.execute("CREATE TRIGGER injected_fault BEFORE INSERT ON task_results "
               "BEGIN SELECT RAISE(ABORT, 'injected fault'); END")
    task_id = db.add_task(command="true", status="pending")
    engine = create_engine(url)

    def open_uow():
        return open_unit_of_work(engine)

    runner = Runner(open_uow, 60.0)
    run_id = "run-unrecordable"

    def worker_logged():
        return any(record.name == "taskq_api.service.runner"
                   and run_id in record.getMessage()
                   for record in caplog.records)

    async def scenario():
        async with runner.serve(1, 0.1):
            runner.submit(run_id, task_id)
            loops = int(_DEADLINE_S / 0.01)
            for _ in range(loops):
                if worker_logged():
                    break
                await asyncio.sleep(0.01)
            assert worker_logged(), "the worker never reported the failed run"
            # Without any shutdown, the task must not remain RUNNING.
            for _ in range(loops):
                if db.task_status(task_id) != "running":
                    break
                await asyncio.sleep(0.01)
            return db.task_status(task_id)

    try:
        status_before_shutdown = asyncio.run(scenario())
        assert status_before_shutdown == "interrupted"
    finally:
        engine.dispose()
        db.engine.dispose()
