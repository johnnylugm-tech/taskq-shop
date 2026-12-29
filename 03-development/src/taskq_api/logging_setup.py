"""[FR-09] Logging configuration of the service.

Citations: SPEC.md:299-300; SRS.md:150; SAD.md:86
"""

import json
import logging
from datetime import datetime, timezone

from taskq_api.config import Settings

TEXT_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class JsonFormatter(logging.Formatter):
    """[FR-09] Format each record as one JSON object on a line of its own.

    Citations: SPEC.md:300; SRS.md:150
    """

    def format(self, record: logging.LogRecord) -> str:
        """[FR-09] Return the record as JSON; `exception` is null without a traceback.

        Citations: SPEC.md:300; SRS.md:150
        """
        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
                "exception": record.exc_info and self.formatException(record.exc_info),
            }
        )


def configure_logging(settings: Settings) -> None:
    """[FR-09] Send the log records of this package to stderr, as the settings ask.

    The handler is replaced, not added, so a second start does not duplicate any line.

    Citations: SPEC.md:299-300; SRS.md:150; SAD.md:86
    """
    handler = logging.StreamHandler()
    handler.setFormatter(
        JsonFormatter() if settings.log_format == "json" else logging.Formatter(TEXT_FORMAT)
    )
    package_logger = logging.getLogger("taskq_api")
    package_logger.setLevel(settings.log_level)
    package_logger.handlers = [handler]
