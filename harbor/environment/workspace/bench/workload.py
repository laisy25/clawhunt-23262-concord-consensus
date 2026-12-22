"""Deterministic CONCORD workloads used by ``bench/bench.py``.

This module is protected: the hidden acceptance runs use the same scenario
generator with hidden seeds and sizes.  A scenario is a configuration plus a
tick-indexed list of client/network operations.  Every operation only uses the
public ``concord`` API, so the same driver runs against the baseline and any
optimised implementation.
"""

from __future__ import annotations

from typing import Any

from concord import Cluster, ClusterConfig

PROFILES: dict[str, dict[str, int]] = {
    "replication": {"size": 2400},
    "failover": {"size": 300},
    "mixed": {"size": 200},
    "scaling": {"size": 300},
}

DEFAULT_SEED = 23062


def make_command(index: int) -> str:
    """Return the deterministic client command for proposal number ``index``."""
    if index % 11 == 10:
        return f"DEL key{index % 17}"
    if index % 5 == 4:
        return f"ADD counter {index % 7 + 1}"
    return f"SET key{index % 17} v{index % 97}"


def config_for(profile: str, seed: int) -> ClusterConfig:
    """Return the cluster configuration used by ``profile``."""
    if profile in ("replication", "scaling"):
        return ClusterConfig(
            node_ids=("n1", "n2", "n3", "n4", "n5"),
            seed=seed,
            election_timeout=(15, 30),
            heartbeat_interval=10,
            max_entries_per_append=64,
            snapshot_interval=10000,
            latency=2,
            read_timeout=60,
        )
    if profile == "failover":
        return ClusterConfig(
            node_ids=("n1", "n2", "n3", "n4", "n5"),
            seed=seed,
            election_timeout=(15, 30),
            heartbeat_interval=10,
            max_entries_per_append=48,
            snapshot_interval=40,
            latency=2,
            read_timeout=50,
        )
    if profile == "mixed":
        return ClusterConfig(
            node_ids=("n1", "n2", "n3", "n4", "n5"),
            seed=seed,
            election_timeout=(12, 24),
            heartbeat_interval=8,
            max_entries_per_append=32,
            snapshot_interval=30,
            latency=2,
            read_timeout=40,
        )
    raise ValueError(f"unknown profile: {profile!r}")


def _replication_ops(size: int, ticks: int, read_every: int) -> list[tuple[Any, ...]]:
    """Build proposals every two ticks plus periodic leader reads."""
    ops: list[tuple[Any, ...]] = []
    for index in range(size):
        ops.append((30 + 2 * index, "propose_leader", make_command(index)))
    for tick in range(50, ticks, read_every):
        ops.append((tick, "read_leader", f"key{(tick // read_every) % 17}"))
    return ops


def build_scenario(
    profile: str, seed: int = DEFAULT_SEED, size: int | None = None
) -> dict[str, Any]:
    """Build the deterministic scenario for ``profile`` and ``seed``."""
    if profile not in PROFILES:
        raise ValueError(f"unknown profile: {profile!r}")
    count = PROFILES[profile]["size"] if size is None else int(size)
    if count < 1:
        raise ValueError("size must be >= 1")
    config = config_for(profile, seed)
    if profile in ("replication", "scaling"):
        ticks = 2 * count + 100
        ops = _replication_ops(count, ticks, 60)
    elif profile == "failover":
        ticks = 2 * count + 400
        ops = _replication_ops(count, ticks, 60)
        for tick in range(120, ticks - 100, 260):
            ops.append((tick, "partition_leader", 90))
    else:
        ticks = 2 * count + 300
        ops = _replication_ops(count, ticks, 9)
        for tick in range(110, ticks - 90, 190):
            ops.append((tick, "partition_leader", 70))
    ops.sort(key=lambda item: item[0])
    return {
        "profile": profile,
        "seed": seed,
        "size": count,
        "ticks": ticks,
        "config": config,
        "ops": ops,
    }


def run_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    """Execute ``scenario`` through the public API and return the cluster summary."""
    config: ClusterConfig = scenario["config"]
    cluster = Cluster(config)
    ops_by_tick: dict[int, list[tuple[Any, ...]]] = {}
    for op in scenario["ops"]:
        ops_by_tick.setdefault(op[0], []).append(op[1:])
    heal_at: int | None = None
    for tick in range(1, scenario["ticks"] + 1):
        cluster.tick()
        if heal_at is not None and tick >= heal_at:
            cluster.heal()
            heal_at = None
        for op in ops_by_tick.get(tick, ()):
            kind = op[0]
            if kind == "propose_leader":
                leader = cluster.leader()
                if leader is not None:
                    cluster.propose(leader, op[1])
            elif kind == "read_leader":
                leader = cluster.leader()
                if leader is not None:
                    cluster.request_read(leader, op[1])
            elif kind == "partition_leader":
                leader = cluster.leader()
                if leader is not None:
                    rest = [node_id for node_id in config.node_ids if node_id != leader]
                    cluster.partition([[leader], rest])
                    heal_at = tick + op[1]
            elif kind == "heal":
                cluster.heal()
                heal_at = None
            else:
                raise ValueError(f"unknown operation: {kind!r}")
    return cluster.summary()
