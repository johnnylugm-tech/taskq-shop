"""[FR-03] Readiness check used by the unauthenticated `/readyz` route.

Citations: SPEC.md:107; SPEC.md:157; SAD.md:123
"""

from taskq_api.repository.session import UnitOfWork


def check_ready(uow: UnitOfWork) -> None:
    """[FR-03] Raise when the database cannot be reached.

    The migration check and the 503 problem document belong to FR-09. Until then a
    failure surfaces as a 500, so the service never reports ready without a database.

    Citations: SPEC.md:157; SRS.md:64
    """
    uow.ping()
