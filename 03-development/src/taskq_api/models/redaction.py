# pragma: no error-handling - pure text substitution, no I/O
"""[NFR-04] Line-based redaction of secrets.

Citations: SPEC.md:206-210; SRS.md:225; SAD.md:146; SAD.md:306
"""

import re

REDACTED = "[REDACTED]"
_SECRET = re.compile(r"sk-[A-Za-z0-9_-]{8,}|token=\S+|Bearer\s+\S+|postgres(ql)?://[^\s]+")


def redact(text: str) -> str:
    """[NFR-04] Replace every line that holds a secret with `[REDACTED]`.

    Citations: SPEC.md:209-210; SRS.md:225
    """
    return "\n".join(REDACTED if _SECRET.search(line) else line for line in text.split("\n"))
