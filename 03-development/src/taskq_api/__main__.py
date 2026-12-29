"""[FR-01] [FR-03] [FR-06] [FR-07] Management entry point `python -m taskq_api`.

The commands so far are `key create`, `seed` and `migrate`. `healthcheck` arrives with FR-09.

Citations: SPEC.md:54; SPEC.md:105; SRS.md:105; SRS.md:124; SAD.md:83
"""

import argparse
import sys

from taskq_api.config import load_settings
from taskq_api.models.records import Scope
from taskq_api.service.admin import create_key, migrate, seed_tasks


def _build_parser() -> argparse.ArgumentParser:
    """[FR-03] [FR-06] [FR-07] Describe the command line.

    Citations: SPEC.md:54; SPEC.md:105; SRS.md:62; SRS.md:105; SRS.md:124
    """
    parser = argparse.ArgumentParser(prog="python -m taskq_api")
    commands = parser.add_subparsers(dest="command", required=True)
    key = commands.add_parser("key", help="manage API keys")
    key_commands = key.add_subparsers(dest="key_command", required=True)
    create = key_commands.add_parser("create", help="create a key and print it once")
    create.add_argument("--scope", required=True, choices=[scope.value for scope in Scope])
    commands.add_parser("seed", help="insert sample tasks")
    commands.add_parser("migrate", help="upgrade the database schema to the newest revision")
    return parser


def main(argv: list[str]) -> int:
    """[FR-03] [FR-06] [FR-07] Run the command and return the exit code.

    Citations: SPEC.md:54; SPEC.md:105; SRS.md:62; SRS.md:105; SRS.md:124
    """
    arguments = _build_parser().parse_args(argv)
    settings = load_settings()
    if arguments.command == "seed":
        print(f"Inserted {seed_tasks(settings)} sample tasks.")
    elif arguments.command == "migrate":
        print(f"The database schema is at revision {migrate()}.")
    else:
        print(create_key(settings, Scope(arguments.scope)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
