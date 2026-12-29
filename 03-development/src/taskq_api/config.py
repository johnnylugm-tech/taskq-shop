"""[FR-01] [FR-02] [FR-05] [FR-06] [FR-08] Settings read from the TASKQ_* environment variables.

Citations: SPEC.md:291-297
"""

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    """[FR-01] [FR-02] [FR-05] [FR-06] [FR-08] Service configuration.

    The database URL is kept out of repr().

    `task_timeout` and `drain_timeout` are in seconds. `max_concurrent` is the number of
    runs that execute at the same time. `rate_burst` is the capacity of a token bucket and
    `rate_per_sec` the number of tokens it regains each second.

    Citations: SPEC.md:291-297; SRS.md:47; SRS.md:85; SRS.md:102-103; SRS.md:133-134
    """

    db_url: str = field(repr=False)
    db_pool_size: int
    task_timeout: float
    max_concurrent: int
    drain_timeout: float
    rate_burst: int
    rate_per_sec: float


def load_settings() -> Settings:
    """[FR-01] [FR-02] [FR-05] [FR-06] [FR-08] Read the settings from the current environment.

    Citations: SPEC.md:291-297; SRS.md:47; SRS.md:85; SRS.md:102-103; SRS.md:133-134
    """
    return Settings(
        db_url=os.environ.get("TASKQ_DB_URL", "sqlite:///./taskq.db"),
        db_pool_size=int(os.environ.get("TASKQ_DB_POOL_SIZE", "5")),
        task_timeout=float(os.environ.get("TASKQ_TASK_TIMEOUT", "10.0")),
        max_concurrent=int(os.environ.get("TASKQ_MAX_CONCURRENT", "8")),
        drain_timeout=float(os.environ.get("TASKQ_DRAIN_TIMEOUT", "30.0")),
        rate_burst=int(os.environ.get("TASKQ_RATE_BURST", "20")),
        rate_per_sec=float(os.environ.get("TASKQ_RATE_PER_SEC", "5.0")),
    )
