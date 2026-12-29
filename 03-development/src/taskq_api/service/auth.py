"""[FR-03] Authentication of API keys.

Citations: SPEC.md:103-106; SRS.md:59-63; SAD.md:116
"""

import hashlib
import hmac

from taskq_api.errors import UnauthenticatedError
from taskq_api.models.records import ApiKey
from taskq_api.repository.session import UnitOfWork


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
    if key is None or not key_matches(presented, key.key_hash) or key.revoked_at is not None:
        raise UnauthenticatedError("The API key is not valid.")
    return key
