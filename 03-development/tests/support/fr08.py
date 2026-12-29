"""Helpers of test_fr08.py."""

import asyncio
import time

from test_fr02 import RunApi


START_DEADLINE_S = 10.0


class ChildRecorder:
    """Starts the real children and remembers them, their peak number and their starters."""

    def __init__(self, real_exec):
        self._real_exec = real_exec
        self._starting = 0
        self.processes = []
        self.starters = []
        self.peak_running = 0

    async def __call__(self, *argv, **kwargs):
        self.starters.append(asyncio.current_task())
        self._starting += 1
        running = sum(process.returncode is None for process in self.processes)
        self.peak_running = max(self.peak_running, running + self._starting)
        try:
            process = await self._real_exec(*argv, **kwargs)
            self.processes.append(process)
        finally:
            self._starting -= 1
        return process


class RunnerApi(RunApi):
    """Client whose app can be shut down, or cancelled, in the middle of a test."""

    running = False

    def start(self):
        super().start()
        self.running = True

    def stop(self):
        """Shut the service down; does nothing the second time."""
        if self.running:
            self.running = False
            super().stop()

    def cancel(self):
        """Cancel the lifespan and return the name of the exception that comes out of it."""
        self.running = False
        try:
            return self.runner.run(self._cancel())
        finally:
            self.runner.close()

    async def _cancel(self):
        self.lifespan.cancel()
        (outcome,) = await asyncio.gather(self.lifespan, return_exceptions=True)
        return type(outcome).__name__

    def wait_until(self, condition):
        """Let the event loop work until the condition holds."""
        deadline = time.monotonic() + START_DEADLINE_S
        while not condition():
            assert time.monotonic() < deadline, "the expected state was not reached"
            self.runner.run(asyncio.sleep(0.01))
