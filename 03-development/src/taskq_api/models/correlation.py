"""[FR-10] Correlation id of the request that is being handled.

Citations: SPEC.md:167; SRS.md:162; SAD.md:147
"""

from contextvars import ContextVar

# None outside a request, for example in the workers of the runner.
correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)
