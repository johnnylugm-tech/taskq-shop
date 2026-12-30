# pragma: no error-handling - data and type declarations only
"""[FR-01] [FR-03] [FR-04] [FR-05] [FR-09] [FR-10] Errors carrying their HTTP status and problem type.

Citations: SPEC.md:337-344; SRS.md:30-35; SRS.md:86; SRS.md:145-147; SRS.md:163
"""

from collections.abc import Mapping


class AppError(Exception):
    """[FR-01] [FR-10] Base error; `detail` must be safe to show to a client.

    `headers` are sent with the answer, next to those that every answer has.
    The base class itself stands for an unexpected failure.

    Citations: SPEC.md:166; SPEC.md:337-344; SRS.md:161
    """

    status = 500
    type = "/errors/internal"
    title = "Internal server error"

    def __init__(self, detail: str, headers: Mapping[str, str] | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.headers = headers or {}


class ValidationFailedError(AppError):
    """[FR-01] The request breaks a validation rule.

    Citations: SPEC.md:337; SRS.md:30
    """

    status = 422
    type = "/errors/validation"
    title = "Validation failed"


class UnauthenticatedError(AppError):
    """[FR-03] The request carries no valid API key.

    Citations: SPEC.md:338; SRS.md:59
    """

    status = 401
    type = "/errors/unauthenticated"
    title = "Unauthenticated"


class ForbiddenError(AppError):
    """[FR-04] The API key does not carry the scope the endpoint requires.

    Citations: SPEC.md:339; SPEC.md:112
    """

    status = 403
    type = "/errors/forbidden"
    title = "Forbidden"


class NotFoundError(AppError):
    """[FR-01] The requested task does not exist.

    Citations: SPEC.md:340; SRS.md:32
    """

    status = 404
    type = "/errors/not-found"
    title = "Not found"


class MethodNotAllowedError(AppError):
    """[FR-10] The path exists, but not for this method.

    SPEC.md 7 has no row for it, so it has the generic type that RFC 7807 defines.

    Citations: SPEC.md:164; SRS.md:159
    """

    status = 405
    type = "about:blank"
    title = "Method Not Allowed"


class ConflictError(AppError):
    """[FR-01] The request conflicts with the current state of a task.

    Citations: SPEC.md:341; SRS.md:31; SRS.md:35
    """

    status = 409
    type = "/errors/conflict"
    title = "Conflict"


class RateLimitedError(AppError):
    """[FR-05] The API key has no token left; a retry can succeed after `retry_after_s`.

    Citations: SPEC.md:118; SPEC.md:342; SRS.md:86
    """

    status = 429
    type = "/errors/rate-limited"
    title = "Too many requests"

    def __init__(self, retry_after_s: int) -> None:
        super().__init__(
            "The rate limit of this API key is exceeded.",
            headers={"Retry-After": str(retry_after_s)},
        )


class NotReadyError(AppError):
    """[FR-09] The service cannot work yet; `detail` names the readiness check that failed.

    Citations: SPEC.md:157; SPEC.md:343; SRS.md:145-147
    """

    status = 503
    type = "/errors/not-ready"
    title = "Not ready"
