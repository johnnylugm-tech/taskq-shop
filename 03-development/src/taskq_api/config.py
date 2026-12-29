"""[FR-01] Settings read from the TASKQ_* environment variables.

Citations: SPEC.md:291
"""

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    """[FR-01] Service configuration; the database URL is kept out of repr().

    Citations: SPEC.md:291
    """

    db_url: str = field(repr=False)


def load_settings() -> Settings:
    """[FR-01] Read the settings from the current environment.

    Citations: SPEC.md:291
    """
    return Settings(db_url=os.environ.get("TASKQ_DB_URL", "sqlite:///./taskq.db"))
