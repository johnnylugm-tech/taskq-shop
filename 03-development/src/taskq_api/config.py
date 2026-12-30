# pragma: no error-handling - an invalid setting has to stop the start-up
"""[FR-01] [FR-02] [FR-05] [FR-06] [FR-08] [FR-09] Settings read from the TASKQ_* environment variables.

Citations: SPEC.md:291-302
"""

import os
from dataclasses import dataclass, field

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
LOG_FORMATS = ("json", "text")


@dataclass(frozen=True)
class Settings:
    """[FR-01] [FR-02] [FR-05] [FR-06] [FR-08] [FR-09] Service configuration.

    The database URL is kept out of repr().

    `task_timeout` and `drain_timeout` are in seconds. `max_concurrent` is the number of
    runs that execute at the same time. `rate_burst` is the capacity of a token bucket and
    `rate_per_sec` the number of tokens it regains each second.
    `host` and `port` repeat what `make run` passes to the server.

    Citations: SPEC.md:291-302; SRS.md:47; SRS.md:85; SRS.md:102-103; SRS.md:133-134;
    SRS.md:149-150
    """

    db_url: str = field(repr=False)
    db_pool_size: int
    task_timeout: float
    max_concurrent: int
    drain_timeout: float
    rate_burst: int
    rate_per_sec: float
    log_level: str
    log_format: str
    host: str
    port: int


def _read_choice(name: str, default: str, allowed: tuple[str, ...]) -> str:
    """[FR-09] Read a variable that accepts only the listed values, or raise ValueError.

    Citations: SPEC.md:299-300; SRS.md:150
    """
    value = os.environ.get(name, default)
    if value not in allowed:
        raise ValueError(f"{name} must be one of: {', '.join(allowed)}.")
    return value


def load_settings() -> Settings:
    """[FR-01] [FR-02] [FR-05] [FR-06] [FR-08] [FR-09] Read the settings from the environment.

    Citations: SPEC.md:291-302; SRS.md:47; SRS.md:85; SRS.md:102-103; SRS.md:133-134;
    SRS.md:149-150
    """
    return Settings(
        db_url=os.environ.get("TASKQ_DB_URL", "sqlite:///./taskq.db"),
        db_pool_size=int(os.environ.get("TASKQ_DB_POOL_SIZE", "5")),
        task_timeout=float(os.environ.get("TASKQ_TASK_TIMEOUT", "10.0")),
        max_concurrent=int(os.environ.get("TASKQ_MAX_CONCURRENT", "8")),
        drain_timeout=float(os.environ.get("TASKQ_DRAIN_TIMEOUT", "30.0")),
        rate_burst=int(os.environ.get("TASKQ_RATE_BURST", "20")),
        rate_per_sec=float(os.environ.get("TASKQ_RATE_PER_SEC", "5.0")),
        log_level=_read_choice("TASKQ_LOG_LEVEL", "INFO", LOG_LEVELS),
        log_format=_read_choice("TASKQ_LOG_FORMAT", "json", LOG_FORMATS),
        host=os.environ.get("TASKQ_HOST", "127.0.0.1"),
        port=int(os.environ.get("TASKQ_PORT", "8000")),
    )


def load_cors_origins() -> tuple[str, ...]:
    """[NFR-02] Read the comma-separated origins that CORS admits; none by default.

    Read apart from the other settings because the middleware is built with the application.

    Citations: SPEC.md:193; SPEC.md:298; SRS.md:199
    """
    listed = os.environ.get("TASKQ_CORS_ORIGINS", "").split(",")
    return tuple(origin.strip() for origin in listed if origin.strip())
