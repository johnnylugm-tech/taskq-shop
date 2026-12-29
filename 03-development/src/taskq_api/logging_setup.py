"""[FR-09] [FR-10] Logging configuration of the service.

Citations: SPEC.md:167; SPEC.md:299-300; SRS.md:150; SRS.md:162; SAD.md:86
"""

import json
import logging
from datetime import datetime, timezone

from taskq_api.config import Settings
from taskq_api.models.correlation import correlation_id

TEXT_FORMAT = "%(asctime)s %(levelname)s %(name)s [%(correlation_id)s]: %(message)s"


def _add_correlation_id(record: logging.LogRecord) -> bool:
    """[FR-10] Attach the id of the current request, or None, to the record; keep every record.

    Citations: SPEC.md:167; SRS.md:162; SAD.md:86
    """
    record.correlation_id = correlation_id.get()
    return True


class JsonFormatter(logging.Formatter):
    """[FR-09] [FR-10] Format each record as one JSON object on a line of its own.

    Citations: SPEC.md:300; SRS.md:150
    """

    def format(self, record: logging.LogRecord) -> str:
        """[FR-09] [FR-10] Return the record as JSON; `exception` is null without a traceback.

        Citations: SPEC.md:167; SPEC.md:300; SRS.md:150; SRS.md:162
        """
        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "correlation_id": getattr(record, "correlation_id", None),
                "message": record.getMessage(),
                "exception": record.exc_info and self.formatException(record.exc_info),
            }
        )


def configure_logging(settings: Settings) -> None:
    """[FR-09] [FR-10] Send the log records of this package to stderr, as the settings ask.

    The handler is replaced, not added, so a second start does not duplicate any line.

    Citations: SPEC.md:299-300; SRS.md:150; SAD.md:86
    """
    handler = logging.StreamHandler()
    handler.setFormatter(
        JsonFormatter() if settings.log_format == "json" else logging.Formatter(TEXT_FORMAT)
    )
    handler.addFilter(_add_correlation_id)
    package_logger = logging.getLogger("taskq_api")
    package_logger.setLevel(settings.log_level)
    package_logger.handlers = [handler]
