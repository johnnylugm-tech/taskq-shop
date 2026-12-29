"""[FR-01] Management entry point `python -m taskq_api`; no command exists yet.

The commands arrive with their requirements: `key create` (FR-03), `seed` (FR-06),
`migrate` (FR-07) and `healthcheck` (FR-09). Until then every call fails, so that a
script never takes a missing command for a successful one.

Citations: SPEC.md:54; SAD.md:83
"""

import sys

if __name__ == "__main__":
    sys.exit("taskq_api: no management command is implemented yet")
