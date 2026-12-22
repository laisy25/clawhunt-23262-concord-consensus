"""Regression tests for the optimised CONCORD implementation.

These tests exercise the semantic boundaries touched by the optimisation:
majority commit, election restriction (log up-to-date), conflict truncation,
snapshots and InstallSnapshot, the ReadIndex barrier, the state machine and
the canonical trace contract.  They use only the public ``concord`` API so the
same file can be replayed against the fault-injected starter copies.
"""

from __future__ import annotations

import json

import pytest

from concord import (
    NOP_COMMAND,
    Cluster,
    ClusterConfig,
    CommandError,
    ConfigError,
    NodeNotFoundError,
    PartitionError,
    state_digest,
)


def run_ops(config: ClusterConfig, ops: list[tuple], ticks: int) -> Cluster:
    """Run a tick-indexed operation list against a fresh cluster."""
    cluster = Cluster(config)
    by_tick: dict[int, list[tuple]] = {}
    for op in ops:
        by_tick.setdefault(op[0], []).append(op[1:])
    heal_at: int | None = None
    for tick in range(1, ticks + 1):
        cluster.tick()
        if heal_at is not None and tick >= heal_at:
            cluster.heal()
            heal_at = None
        for op in by_tick.get(tick, ()):
            kind = op[0]
            if kind == "propose_leader":
                leader = cluster.leader()
                if leader is not None:
                    cluster.propose(leader, op[1])
            elif kind == "propose":
                cluster.propose(op[1], op[2])
            elif kind == "read_leader":
                leader = cluster.leader()
                if leader is not None:
                    cluster.request_read(leader, op[1])
            elif kind == "read":
                cluster.request_read(op[1], op[2])
            elif kind == "partition":
                cluster.partition(op[1])
            elif kind == "heal":
                cluster.heal()
            elif kind in ("partition_leader", "partition_leader_plus_one"):
                leader = cluster.leader()
                if leader is not None:
                    rest = [node for node in config.node_ids if node != leader]
                    if kind == "partition_leader":
                        cluster.partition([[leader], rest])
                    else:
                        cluster.partition([[leader, rest[0]], rest[1:]])
                    heal_at = tick + op[1]
            elif kind == "partition_follower_alone":
                followers = [
                    node
                    for node in config.node_ids
                    if cluster.state(node)["role"] != "leader"
                ]
                if len(followers) == len(config.node_ids) - 1 and followers:
                    lagging = followers[0]
                    rest = [node for node in config.node_ids if node != lagging]
                    cluster.partition([[lagging], rest])
                    heal_at = tick + op[1]
            else:
                raise AssertionError(f"unknown operation {kind!r}")
    return cluster


def parse_trace(cluster: Cluster) -> list[dict]:
    """Parse trace lines into dictionaries."""
    return [json.loads(line) for line in cluster.trace_lines()]


def read_events(cluster: Cluster) -> list[dict]:
    """Return terminal read events in trace order."""
    return [item for item in parse_trace(cluster) if item["ev"] == "read"]


def base(**overrides: object) -> ClusterConfig:
    """Return a fast deterministic configuration with overrides."""
    values: dict[str, object] = {
        "seed": 211,
        "election_timeout": (15, 30),
        "heartbeat_interval": 10,
        "max_entries_per_append": 64,
        "snapshot_interval": 0,
        "latency": 2,
        "read_timeout": 40,
    }
    values.update(overrides)
    return ClusterConfig(**values)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# quorum commit, elections and conflict resolution
# ---------------------------------------------------------------------------


def test_quorum_commit_requires_majority() -> None:
    """With only leader + one follower reachable, commit must not advance."""
    config = base(heartbeat_interval=10, election_timeout=(18, 30), read_timeout=30)
    cluster = Cluster(config)
    cluster.run(60)
    leader = cluster.leader()
    assert leader is not None
    before = cluster.state(leader)
    assert before["commit_index"] == 1
    rest = [node for node in config.node_ids if node != leader]
    cluster.partition([[leader, rest[0]], rest[1:]])
    cluster.propose(leader, "SET lonely yes")
    cluster.tick()
    cluster.propose(leader, "ADD counter 1")
    for _ in range(8):
        cluster.tick()
    during = cluster.state(leader)
    assert during["commit_index"] == before["commit_index"]
    assert during["last_applied"] == before["last_applied"]
    assert during["last_log_index"] == 3
    assert during["kv"] == {}
    applied = [item for item in parse_trace(cluster) if item["ev"] == "apply"]
    assert all(item["index"] <= 1 for item in applied)
    cluster.heal()
    cluster.run(80)
    final_kv = {node: cluster.state(node)["kv"] for node in config.node_ids}
    assert all(kv == {"lonely": "yes", "counter": 1} for kv in final_kv.values()), (
        final_kv
    )


def test_stale_follower_cannot_win_and_committed_entries_survive() -> None:
    """An isolated stale follower campaigns with a higher term but must lose."""
    config = base(heartbeat_interval=8, election_timeout=(12, 24), latency=1)
    ops: list[tuple] = [
        (52, "partition_follower_alone", 100),
        (58, "propose_leader", "SET sentinel one"),
        (60, "propose_leader", "SET sentinel two"),
        (62, "propose_leader", "ADD counter 2"),
        (64, "propose_leader", "ADD counter 3"),
        (70, "read_leader", "sentinel"),
        (200, "read_leader", "sentinel"),
    ]
    cluster = run_ops(config, ops, 330)
    leader = cluster.leader()
    assert leader is not None
    expected = {"sentinel": "two", "counter": 5}
    kvs = {node: cluster.state(node)["kv"] for node in config.node_ids}
    assert all(kv == expected for kv in kvs.values()), kvs
    reads = [item for item in read_events(cluster) if item["status"] == "ok"]
    assert len(reads) == 2
    assert all(item["value"] == "two" for item in reads)
    for item in parse_trace(cluster):
        if item["ev"] == "role" and item["role"] == "leader":
            assert (
                item["node"] == leader or item["term"] < cluster.state(leader)["term"]
            )


def test_conflicting_uncommitted_entries_are_truncated() -> None:
    """Ghost entries appended by an isolated old leader disappear after healing."""
    config = base(
        election_timeout=(18, 30), heartbeat_interval=8, snapshot_interval=10, latency=1
    )
    ops: list[tuple] = [
        (51, "partition_leader", 120),
        (53, "propose_leader", "SET ghost0 yes"),
        (56, "propose_leader", "SET ghost1 yes"),
        (59, "propose_leader", "SET ghost2 yes"),
        (86, "propose_leader", "SET real0 yes"),
        (90, "propose_leader", "SET real1 yes"),
        (94, "propose_leader", "SET real2 yes"),
        (98, "propose_leader", "ADD counter 4"),
        (220, "read_leader", "counter"),
    ]
    cluster = run_ops(config, ops, 340)
    leader = cluster.leader()
    assert leader is not None
    expected = {"real0": "yes", "real1": "yes", "real2": "yes", "counter": 4}
    kvs = {node: cluster.state(node)["kv"] for node in config.node_ids}
    assert all(kv == expected for kv in kvs.values()), kvs
    for ghost in ("ghost0", "ghost1", "ghost2"):
        assert ghost not in kvs[leader]
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["last_applied"] == state["commit_index"]
        assert state["last_log_index"] >= state["commit_index"]
    reads = [item for item in read_events(cluster) if item["status"] == "ok"]
    assert reads and reads[-1]["value"] == 4


# ---------------------------------------------------------------------------
# snapshots and InstallSnapshot
# ---------------------------------------------------------------------------


def test_snapshot_install_catches_up_lagging_follower() -> None:
    """A follower isolated past several compactions catches up via InstallSnapshot."""
    config = base(
        election_timeout=(8, 16),
        heartbeat_interval=6,
        snapshot_interval=4,
        max_entries_per_append=8,
        latency=1,
        read_timeout=30,
    )
    ops: list[tuple] = [(31, "partition_follower_alone", 130)]
    ops += [
        (40 + 2 * index, "propose_leader", f"ADD counter {index % 3 + 1}")
        for index in range(25)
    ]
    cluster = run_ops(config, ops, 280)
    trace = parse_trace(cluster)
    installs = [item for item in trace if item["ev"] == "install"]
    snapshots = [item for item in trace if item["ev"] == "snapshot"]
    assert installs, "expected an InstallSnapshot to a lagging follower"
    assert len(snapshots) >= 4
    assert all(item["last_index"] >= 4 for item in installs)
    leader = cluster.leader()
    assert leader is not None
    leader_kv = cluster.state(leader)["kv"]
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["kv"] == leader_kv
        assert state["last_applied"] == state["commit_index"]
        assert state["snapshot_index"] >= 4
    for item in trace:
        if item["ev"] == "apply":
            assert item["command"] == NOP_COMMAND or item["command"].split(" ")[0] in (
                "SET",
                "ADD",
                "DEL",
            )


def test_snapshot_compaction_bounds_log_and_digest() -> None:
    """Snapshots bound the live log and record the correct state digest."""
    config = base(
        node_ids=("n1", "n2", "n3"),
        election_timeout=(8, 14),
        heartbeat_interval=5,
        snapshot_interval=5,
        latency=1,
    )
    ops = [
        (30 + 2 * index, "propose_leader", f"SET key{index % 4} v{index}")
        for index in range(22)
    ]
    cluster = run_ops(config, ops, 140)
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["snapshot_index"] >= 15
        assert state["last_log_index"] - state["snapshot_index"] <= 5
        assert state["last_applied"] == state["commit_index"]
    replay: dict[str, dict[str, object]] = {node: {} for node in config.node_ids}
    for item in parse_trace(cluster):
        if item["ev"] == "apply" and item["command"] != NOP_COMMAND:
            parts = item["command"].split(" ")
            if parts[0] == "SET":
                replay[item["node"]][parts[1]] = parts[2]
        elif item["ev"] == "snapshot":
            assert item["state_digest"] == state_digest(replay[item["node"]])


def test_snapshot_disabled_keeps_full_log() -> None:
    """With snapshot_interval=0 no snapshot/install events occur and all entries stay."""
    config = base(
        node_ids=("n1", "n2", "n3"),
        election_timeout=(8, 16),
        heartbeat_interval=5,
        snapshot_interval=0,
        latency=1,
    )
    ops = [(30 + 2 * index, "propose_leader", "ADD counter 1") for index in range(14)]
    cluster = run_ops(config, ops, 110)
    trace = parse_trace(cluster)
    assert not [item for item in trace if item["ev"] in ("snapshot", "install")]
    leader = cluster.leader()
    assert leader is not None
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["snapshot_index"] == 0
        assert state["last_log_index"] == 15
        assert state["kv"] == {"counter": 14}


# ---------------------------------------------------------------------------
# ReadIndex barrier and state machine
# ---------------------------------------------------------------------------


def test_read_requires_majority_confirmation() -> None:
    """A read on leader + one follower must not resolve until a majority confirms."""
    config = base(
        election_timeout=(12, 24), heartbeat_interval=8, read_timeout=10, latency=1
    )
    ops: list[tuple] = [
        (58, "propose_leader", "SET a 1"),
        (61, "partition_leader_plus_one", 12),
        (62, "read_leader", "a"),
        (85, "read_leader", "a"),
    ]
    cluster = run_ops(config, ops, 110)
    reads = read_events(cluster)
    assert len(reads) == 2
    assert reads[0]["status"] == "timeout"
    assert reads[0]["tick"] == 72
    assert reads[1]["status"] == "ok"
    assert reads[1]["value"] == "1"
    assert reads[0]["read_index"] == 2
    assert reads[1]["read_index"] >= reads[0]["read_index"]


def test_read_statuses_and_values() -> None:
    """Followers answer not_leader; an uncommitted-term leader answers not_ready."""
    config = base(
        node_ids=("n1", "n2", "n3"),
        election_timeout=(8, 18),
        heartbeat_interval=5,
        latency=2,
        read_timeout=20,
    )
    ops: list[tuple] = [
        (4, "read", "n1", "x"),
        (5, "read", "n2", "x"),
        (6, "read", "n3", "x"),
        (30, "propose_leader", "SET x 7"),
    ]
    ops += [(tick, "read_leader", "x") for tick in range(6, 48)]
    cluster = run_ops(config, ops, 95)
    reads = read_events(cluster)
    statuses = {item["status"] for item in reads}
    assert {"not_leader", "not_ready", "ok"} <= statuses
    assert all(item["status"] in {"not_leader", "not_ready", "ok"} for item in reads)
    values = [item["value"] for item in reads if item["status"] == "ok"]
    assert values and set(values) <= {None, "7"}
    assert "7" in values
    leader = cluster.leader()
    assert leader is not None
    assert cluster.state(leader)["kv"] == {"x": "7"}
    assert cluster.summary()["pending_reads"] == []


def test_command_state_machine_and_apply_results() -> None:
    """SET/ADD/DEL results follow the contract and replay exactly."""
    config = base(
        node_ids=("n1", "n2", "n3"),
        election_timeout=(8, 16),
        heartbeat_interval=5,
        snapshot_interval=0,
        latency=1,
    )
    commands = [
        "SET a 1",
        "ADD a 2",
        "ADD b 5",
        "SET c hello",
        "ADD c 3",
        "DEL c",
        "DEL missing",
        "SET a x",
        "ADD a 1",
        "DEL a",
        "SET a 2",
        "ADD a 1",
    ]
    ops = [
        (30 + 2 * index, "propose_leader", command)
        for index, command in enumerate(commands)
    ]
    cluster = run_ops(config, ops, 120)
    leader = cluster.leader()
    assert leader is not None
    for node in config.node_ids:
        assert cluster.state(node)["kv"] == {"b": 5, "a": 1}
    replay: dict[str, object] = {}
    expected_results: list[object] = []
    for command in commands:
        parts = command.split(" ")
        if parts[0] == "SET":
            expected_results.append(replay.get(parts[1]))
            replay[parts[1]] = parts[2]
        elif parts[0] == "ADD":
            previous = replay.get(parts[1], 0)
            previous = previous if isinstance(previous, int) else 0
            replay[parts[1]] = previous + int(parts[2])
            expected_results.append(replay[parts[1]])
        else:
            expected_results.append(replay.pop(parts[1], None))
    applied = [
        item
        for item in parse_trace(cluster)
        if item["ev"] == "apply" and item["node"] == leader
    ]
    assert [item["command"] for item in applied] == [NOP_COMMAND] + commands
    assert [item["result"] for item in applied] == [None] + expected_results


# ---------------------------------------------------------------------------
# batch catch-up, determinism, API surface and trace accounting
# ---------------------------------------------------------------------------


def test_three_node_quorum_and_batch_catch_up() -> None:
    """A 3-node cluster commits with one peer and catches up in bounded batches."""
    config = base(
        node_ids=("n1", "n2", "n3"),
        election_timeout=(8, 16),
        heartbeat_interval=6,
        max_entries_per_append=2,
        snapshot_interval=0,
        latency=1,
    )
    ops: list[tuple] = [(31, "partition_follower_alone", 80)]
    ops += [(40 + 2 * index, "propose_leader", "ADD counter 1") for index in range(16)]
    cluster = run_ops(config, ops, 200)
    leader = cluster.leader()
    assert leader is not None
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["kv"] == {"counter": 16}
        assert state["last_applied"] == state["commit_index"]
    for item in parse_trace(cluster):
        if item["ev"] == "send" and item["msg"]["rpc"] == "AppendEntries":
            assert len(item["msg"]["entries"]) <= 2


def test_trace_determinism_and_accounting() -> None:
    """Identical scenarios produce identical traces; accounting adds up."""
    config = base(
        election_timeout=(8, 14), heartbeat_interval=5, snapshot_interval=6, latency=1
    )
    ops: list[tuple] = [
        (30 + 2 * index, "propose_leader", f"ADD k{index % 3} {index % 4 + 1}")
        for index in range(6)
    ]
    ops += [
        (28, "read_leader", "k0"),
        (48, "partition_leader", 18),
        (52, "propose_leader", "SET ghost no"),
        (54, "propose_leader", "ADD k0 1"),
        (60, "read_leader", "k0"),
    ]
    first = run_ops(config, ops, 110)
    second = run_ops(config, ops, 110)
    assert first.trace_lines() == second.trace_lines()
    assert first.summary() == second.summary()
    summary = first.summary()
    events = parse_trace(first)
    dropped = [item for item in events if item["ev"] == "send" and item["due"] is None]
    in_flight = [
        item
        for item in events
        if item["ev"] == "send"
        and item["due"] is not None
        and item["due"] > summary["ticks"]
    ]
    assert summary["messages_sent"] == len(
        [item for item in events if item["ev"] == "send"]
    )
    assert summary["messages_dropped"] == len(dropped)
    assert summary["messages_sent"] == summary["messages_delivered"] + len(
        dropped
    ) + len(in_flight)
    assert len(first.trace_lines()) == summary["trace_events"]
    for item in events:
        assert isinstance(item["tick"], int)
        if item["ev"] == "apply":
            assert "node" in item and "index" in item and "result" in item
    assert summary["trace_digest"] == first.trace_digest()


def test_api_errors_and_helpers() -> None:
    """Invalid configuration, commands, nodes and partitions raise explicit errors."""
    with pytest.raises(ConfigError):
        ClusterConfig(election_timeout=(4, 2))
    with pytest.raises(ConfigError):
        ClusterConfig(heartbeat_interval=0)
    cluster = Cluster(base())
    cluster.run(40)
    for command in ("SET a", "ADD a x", "DEL", "NOP", "GET a"):
        with pytest.raises(CommandError):
            cluster.propose("n1", command)
    with pytest.raises(NodeNotFoundError):
        cluster.propose("nope", "SET a 1")
    with pytest.raises(NodeNotFoundError):
        cluster.request_read("nope", "a")
    with pytest.raises(NodeNotFoundError):
        cluster.state("nope")
    with pytest.raises(PartitionError):
        cluster.partition([["n1"], ["n2"]])
    with pytest.raises(PartitionError):
        cluster.partition([["n1", "n2", "n3", "n4"], ["n5"], ["n5"]])
    assert state_digest({}) == "44136fa355b3678a"
    assert state_digest({"b": "2", "a": "1"}) == state_digest({"a": "1", "b": "2"})
    assert cluster.summary()["trace_digest"] == cluster.trace_digest()
    assert cluster.summary()["final_states"]["n1"]["role"] in (
        "leader",
        "follower",
        "candidate",
    )


def test_partition_leadership_transfer_and_read_after_heal() -> None:
    """After a leader partition, the majority elects a new leader and reads recover."""
    config = base(
        election_timeout=(10, 22), heartbeat_interval=8, snapshot_interval=20, latency=1
    )
    ops: list[tuple] = [
        (45, "propose_leader", "SET base yes"),
        (60, "partition_leader", 60),
        (62, "propose_leader", "SET ghost no"),
        (65, "read_leader", "base"),
        (75, "propose_leader", "ADD counter 2"),
        (78, "propose_leader", "SET real ok"),
        (100, "read_leader", "real"),
        (140, "read_leader", "real"),
        (150, "read_leader", "counter"),
        (160, "read", "n1", "real"),
        (160, "read", "n2", "real"),
        (160, "read", "n3", "real"),
        (160, "read", "n4", "real"),
        (160, "read", "n5", "real"),
    ]
    cluster = run_ops(config, ops, 240)
    leader = cluster.leader()
    assert leader is not None
    expected = {"base": "yes", "counter": 2, "real": "ok"}
    kvs = {node: cluster.state(node)["kv"] for node in config.node_ids}
    assert all(kv == expected for kv in kvs.values()), kvs
    reads = read_events(cluster)
    ok_reads = [item for item in reads if item["status"] == "ok"]
    assert ok_reads and any(item["value"] == "ok" for item in ok_reads)
    assert all(item["status"] in {"ok", "timeout", "not_leader"} for item in reads)
    assert all(item["value"] != "no" for item in ok_reads)
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["last_applied"] == state["commit_index"]
        assert state["term"] >= 2
