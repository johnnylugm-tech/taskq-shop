"""[FR-01] [FR-02] Settings read from the TASKQ_* environment variables.

Citations: SPEC.md:291; SPEC.md:293
"""

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    """[FR-01] [FR-02] Service configuration; the database URL is kept out of repr().

    `task_timeout` is in seconds.

    Citations: SPEC.md:291; SPEC.md:293; SRS.md:47
    """

    db_url: str = field(repr=False)
    task_timeout: float


def load_settings() -> Settings:
    """[FR-01] [FR-02] Read the settings from the current environment.

    Citations: SPEC.md:291; SPEC.md:293; SRS.md:47
    """
    return Settings(
        db_url=os.environ.get("TASKQ_DB_URL", "sqlite:///./taskq.db"),
        task_timeout=float(os.environ.get("TASKQ_TASK_TIMEOUT", "10.0")),
    )
