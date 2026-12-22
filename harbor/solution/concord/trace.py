"""Append-only canonical event trace for CONCORD.

Each trace line is one compact JSON object with sorted keys.  The trace is the
primary behavioural contract of the simulator: a scenario is considered
equivalent only when its trace lines are byte-for-byte identical.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


class Trace:
    """Collect canonical JSON lines and expose their SHA-256 digest."""

    def __init__(self) -> None:
        """Create an empty trace."""
        self._lines: list[str] = []

    def emit(self, event: str, **fields: Any) -> None:
        """Append one canonical event line ``{"ev": event, **fields}``."""
        record = {"ev": event}
        record.update(fields)
        line = json.dumps(
            record, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        self._lines.append(line)

    def lines(self) -> list[str]:
        """Return a copy of all trace lines in emission order."""
        return list(self._lines)

    def digest(self) -> str:
        """Return the SHA-256 hex digest of the newline-joined trace lines."""
        payload = "\n".join(self._lines)
        if self._lines:
            payload += "\n"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def __len__(self) -> int:
        """Return the number of emitted events."""
        return len(self._lines)
