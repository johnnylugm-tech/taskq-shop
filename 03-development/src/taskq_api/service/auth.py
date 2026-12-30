# pragma: no error-handling - database errors roll back in UnitOfWork.transaction and are answered by the middleware
"""[FR-03] [FR-04] Authentication of API keys and the scope hierarchy.

Citations: SPEC.md:103-106; SPEC.md:111-112; SRS.md:59-63; SAD.md:116
"""

import hashlib
import hmac

from taskq_api.errors import ForbiddenError, UnauthenticatedError
from taskq_api.models.records import ApiKey, Scope
from taskq_api.repository.session import UnitOfWork

# A higher rank includes every lower one.
SCOPE_RANKS = {Scope.READ: 1, Scope.WRITE: 2, Scope.ADMIN: 3}


def hash_key(plaintext: str) -> str:
    """[FR-03] Return the SHA-256 hex digest under which a key is stored.

    A fast hash is enough: keys are long random tokens, not passwords.

    Citations: SPEC.md:104; SRS.md:60
    """
    return hashlib.sha256(plaintext.encode()).hexdigest()


def key_matches(presented: str, stored_hash: str) -> bool:
    """[FR-03] Compare a presented key with a stored hash in constant time.

    Citations: SPEC.md:104; SRS.md:61
    """
    return hmac.compare_digest(hash_key(presented), stored_hash)


def authenticate(uow: UnitOfWork, presented: str | None) -> ApiKey:
    """[FR-03] Return the key record, or raise UnauthenticatedError.

    Unknown and revoked keys give the same error, so a client cannot tell them apart.

    Citations: SPEC.md:103-106; SRS.md:59; SRS.md:61; SRS.md:63
    """
    if not presented:
        raise UnauthenticatedError("The X-API-Key header is required.")
    with uow.transaction() as repositories:
        key = repositories.keys.find_by_hash(hash_key(presented))
    if key is None or not key_matches(presented, key.key_hash) or key.is_revoked:
        raise UnauthenticatedError("The API key is not valid.")
    return key


def scope_allows(held: Scope, required: Scope) -> bool:
    """[FR-04] Tell whether a key with scope `held` may do what `required` asks for.

    Citations: SPEC.md:111; SRS.md:72
    """
    return SCOPE_RANKS[held] >= SCOPE_RANKS[required]


def authorize(key: ApiKey, required: Scope) -> None:
    """[FR-04] Raise ForbiddenError unless the key carries the required scope.

    The error depends on the scopes alone, so it reveals nothing about the resource.

    Citations: SPEC.md:111-112; SPEC.md:394; SRS.md:74
    """
    if not scope_allows(key.scope, required):
        raise ForbiddenError(f"This operation requires the {required} scope.")
