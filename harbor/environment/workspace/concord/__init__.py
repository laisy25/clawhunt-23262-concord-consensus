"""CONCORD: a deterministic Raft-style replicated-log library.

Public API::

    from concord import Cluster, ClusterConfig

    cluster = Cluster(ClusterConfig(seed=7))
    cluster.run(40)
    leader = cluster.leader()
    cluster.propose(leader, "SET greeting hello")
    cluster.tick()
    cluster.request_read(leader, "greeting")
    summary = cluster.summary()

See ``docs/SPEC.md`` for the authoritative protocol, trace and performance
contract.
"""

from __future__ import annotations

from concord.cluster import Cluster
from concord.log import ReplicatedLog
from concord.model import (
    NOP_COMMAND,
    PROTOCOL_VERSION,
    ClusterConfig,
    CommandError,
    ConfigError,
    Entry,
    LogError,
    NodeNotFoundError,
    PartitionError,
    apply_command,
    stable_hash,
    state_digest,
    validate_command,
)
from concord.replica import Replica
from concord.trace import Trace

__version__ = "1.0.0"

__all__ = [
    "PROTOCOL_VERSION",
    "NOP_COMMAND",
    "Cluster",
    "ClusterConfig",
    "CommandError",
    "ConfigError",
    "Entry",
    "LogError",
    "NodeNotFoundError",
    "PartitionError",
    "ReplicatedLog",
    "Replica",
    "Trace",
    "apply_command",
    "stable_hash",
    "state_digest",
    "validate_command",
    "__version__",
]
