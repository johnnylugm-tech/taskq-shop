# pragma: no error-handling - raises NotReadyError, which the problem handlers and the CLI answer
"""[FR-03] [FR-09] Readiness check behind the `/readyz` route and the `healthcheck` command.

Citations: SPEC.md:107; SPEC.md:157; SPEC.md:160; SAD.md:123
"""

from taskq_api.errors import NotReadyError
from taskq_api.repository.migration_state import head_revision
from taskq_api.repository.session import UnitOfWork


def check_ready(uow: UnitOfWork) -> None:
    """[FR-03] [FR-09] Raise NotReadyError unless the database answers and is at head.

    Any other revision fails, also a missing one or one that this code does not know.

    Citations: SPEC.md:157; SPEC.md:160; SRS.md:145-147
    """
    if uow.schema_revision() != head_revision():
        raise NotReadyError("The schema is not at the newest migration.")
