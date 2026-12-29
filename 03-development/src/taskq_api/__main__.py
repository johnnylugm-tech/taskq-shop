"""[FR-01] [FR-03] Management entry point `python -m taskq_api`.

`key create` is the only command so far. The others arrive with their requirements:
`seed` (FR-06), `migrate` (FR-07) and `healthcheck` (FR-09).

Citations: SPEC.md:54; SPEC.md:105; SAD.md:83
"""

import argparse
import sys

from taskq_api.config import load_settings
from taskq_api.models.records import Scope
from taskq_api.service.admin import create_key


def _build_parser() -> argparse.ArgumentParser:
    """[FR-03] Describe the command line.

    Citations: SPEC.md:105; SRS.md:62
    """
    parser = argparse.ArgumentParser(prog="python -m taskq_api")
    commands = parser.add_subparsers(dest="command", required=True)
    key = commands.add_parser("key", help="manage API keys")
    key_commands = key.add_subparsers(dest="key_command", required=True)
    create = key_commands.add_parser("create", help="create a key and print it once")
    create.add_argument("--scope", required=True, choices=[scope.value for scope in Scope])
    return parser


def main(argv: list[str]) -> int:
    """[FR-03] Run the command and return the exit code.

    Citations: SPEC.md:105; SRS.md:62
    """
    arguments = _build_parser().parse_args(argv)
    print(create_key(load_settings(), Scope(arguments.scope)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
