"""[FR-10] Correlation id of each request and the last-resort 500 answer.

Citations: SPEC.md:164-168; SPEC.md:344-347; SRS.md:159-166; SAD.md:103
"""

import logging
import uuid
from http import HTTPStatus

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from taskq_api.api.problem import render_problem, request_path
from taskq_api.errors import AppError
from taskq_api.models.correlation import correlation_id

logger = logging.getLogger(__name__)


def _trace_answer(scope: Scope, start: Message) -> None:
    """[FR-10] Put the correlation id on the answer that starts; log it unless it is a 2xx.

    Citations: SPEC.md:167; SRS.md:162
    """
    MutableHeaders(scope=start)["X-Correlation-Id"] = str(correlation_id.get())
    status = start["status"]
    if status >= HTTPStatus.MULTIPLE_CHOICES:
        logger.warning("%s %s answered %d", scope["method"], request_path(scope), status)


class CorrelationMiddleware:
    """[FR-10] Gives each request an id that its response and its log records carry.

    Citations: SPEC.md:167; SRS.md:162; SAD.md:103
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """[FR-10] Handle one request under a new correlation id.

        Citations: SPEC.md:167; SRS.md:162
        """
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        token = correlation_id.set(str(uuid.uuid4()))
        try:
            await self._answer(scope, receive, send)
        finally:
            correlation_id.reset(token)

    async def _answer(self, scope: Scope, receive: Receive, send: Send) -> None:
        """[FR-10] Forward the request; turn an unexpected exception into a 500 problem.

        CancelledError is not an Exception, so it propagates.

        Citations: SPEC.md:166-167; SPEC.md:344-347; SRS.md:161-166
        """
        started = False

        async def send_traced(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                _trace_answer(scope, message)
            await send(message)

        try:
            await self._app(scope, receive, send_traced)
        except Exception:
            logger.exception("Unexpected error")
            if started:
                # Too late for another answer; the server has to break the connection off.
                raise
            response = render_problem(scope, AppError("An unexpected error occurred."))
            await response(scope, receive, send_traced)
