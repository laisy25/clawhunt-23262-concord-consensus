"""Core data model, configuration and deterministic helpers for CONCORD.

CONCORD is a small, deterministic Raft-style replicated-log library.  Every
observable value in this module is a pure function of its inputs: hashes are
SHA-256 based and never depend on process state, wall-clock time or the
platform.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

PROTOCOL_VERSION = 1
NOP_COMMAND = "NOP"


class ConfigError(ValueError):
    """Raised when a :class:`ClusterConfig` field is invalid."""


class CommandError(ValueError):
    """Raised when a client command is malformed or reserved."""


class NodeNotFoundError(ValueError):
    """Raised when a node id is not part of the cluster configuration."""


class PartitionError(ValueError):
    """Raised when a partition does not cover every node exactly once."""


class LogError(RuntimeError):
    """Raised when the replicated log would become non-contiguous."""


@dataclass(frozen=True)
class ClusterConfig:
    """Immutable configuration of one deterministic cluster.

    Attributes:
        node_ids: Ordered node identifiers; the order is used for tie-breaks.
        seed: Deterministic seed for election timeouts.
        election_timeout: Inclusive ``(min, max)`` election timeout in ticks.
        heartbeat_interval: Leader heartbeat period in ticks.
        max_entries_per_append: Maximum entries carried by one AppendEntries.
        snapshot_interval: Applied entries between snapshots; ``0`` disables.
        latency: Fixed one-way message latency in ticks.
        read_timeout: Ticks after which a pending linearizable read times out.
    """

    node_ids: tuple[str, ...] = ("n1", "n2", "n3", "n4", "n5")
    seed: int = 1
    election_timeout: tuple[int, int] = (15, 30)
    heartbeat_interval: int = 10
    max_entries_per_append: int = 64
    snapshot_interval: int = 100
    latency: int = 2
    read_timeout: int = 60

    def __post_init__(self) -> None:
        """Validate the configuration as soon as it is constructed."""
        self.validate()

    def validate(self) -> None:
        """Validate every field, raising :class:`ConfigError` on the first problem."""
        if not isinstance(self.node_ids, (tuple, list)) or not self.node_ids:
            raise ConfigError("node_ids must be a non-empty tuple of strings")
        if any(
            not isinstance(node_id, str) or not node_id for node_id in self.node_ids
        ):
            raise ConfigError("node_ids must contain non-empty strings")
        if len(set(self.node_ids)) != len(self.node_ids):
            raise ConfigError("node_ids must be unique")
        if not isinstance(self.seed, int) or isinstance(self.seed, bool):
            raise ConfigError("seed must be an int")
        timeout = self.election_timeout
        if (
            not isinstance(timeout, (tuple, list))
            or len(timeout) != 2
            or any(
                not isinstance(value, int) or isinstance(value, bool)
                for value in timeout
            )
        ):
            raise ConfigError("election_timeout must be a (min, max) pair of ints")
        if timeout[0] < 1 or timeout[0] > timeout[1]:
            raise ConfigError("election_timeout must satisfy 1 <= min <= max")
        for name in (
            "heartbeat_interval",
            "max_entries_per_append",
            "latency",
            "read_timeout",
        ):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ConfigError(f"{name} must be an int >= 1")
        if not isinstance(self.snapshot_interval, int) or isinstance(
            self.snapshot_interval, bool
        ):
            raise ConfigError("snapshot_interval must be an int")
        if self.snapshot_interval < 0:
            raise ConfigError("snapshot_interval must be >= 0 (0 disables snapshots)")

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable copy of the configuration."""
        return {
            "node_ids": list(self.node_ids),
            "seed": self.seed,
            "election_timeout": list(self.election_timeout),
            "heartbeat_interval": self.heartbeat_interval,
            "max_entries_per_append": self.max_entries_per_append,
            "snapshot_interval": self.snapshot_interval,
            "latency": self.latency,
            "read_timeout": self.read_timeout,
        }


@dataclass(frozen=True)
class Entry:
    """One replicated log entry: absolute index, term and client command."""

    index: int
    term: int
    command: str


def stable_hash(*parts: object) -> int:
    """Return a platform-independent 64-bit integer hash of ``parts``."""
    payload = "|".join(str(part) for part in parts).encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big")


def state_digest(kv: dict[str, Any]) -> str:
    """Return the canonical 16-hex-digit digest of an applied key/value state."""
    payload = json.dumps(kv, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def validate_command(command: str) -> None:
    """Validate a client command, raising :class:`CommandError` when malformed.

    Supported commands are ``SET <key> <value>``, ``ADD <key> <delta>`` and
    ``DEL <key>``.  Tokens are separated by single spaces and may not be empty.
    ``NOP`` is reserved for leader no-op entries and is rejected from clients.
    """
    if not isinstance(command, str):
        raise CommandError("command must be a str")
    parts = command.split(" ")
    if any(not part for part in parts):
        raise CommandError(f"malformed command: {command!r}")
    op = parts[0]
    if op == "SET" and len(parts) == 3:
        return
    if op == "ADD" and len(parts) == 3:
        try:
            int(parts[2])
        except ValueError as exc:
            raise CommandError(f"ADD delta must be an integer: {command!r}") from exc
        return
    if op == "DEL" and len(parts) == 2:
        return
    if op == NOP_COMMAND:
        raise CommandError("NOP is reserved for leader no-op entries")
    raise CommandError(f"invalid command: {command!r}")


def apply_command(kv: dict[str, Any], command: str) -> Any:
    """Apply ``command`` to ``kv`` in place and return its deterministic result.

    ``SET`` returns the previous value (or ``None``), ``ADD`` returns the new
    integer value (a non-integer previous value counts as ``0``), ``DEL``
    returns the removed value (or ``None``), and ``NOP`` returns ``None``.
    """
    if command == NOP_COMMAND:
        return None
    parts = command.split(" ")
    op = parts[0]
    if op == "SET":
        key, value = parts[1], parts[2]
        previous = kv.get(key)
        kv[key] = value
        return previous
    if op == "ADD":
        key, delta = parts[1], int(parts[2])
        previous = kv.get(key, 0)
        if not isinstance(previous, int):
            previous = 0
        value = previous + delta
        kv[key] = value
        return value
    if op == "DEL":
        return kv.pop(parts[1], None)
    raise CommandError(f"invalid command: {command!r}")
