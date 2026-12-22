"""Public acceptance tests for CONCORD (protected; do not edit).

These tests pin the authoritative behaviour described in ``docs/SPEC.md``:
elections, log replication and conflict truncation, quorum commit, snapshots
and snapshot installation, linearizable ReadIndex barriers, the deterministic
trace format and the public API contracts.

A few tests check exact golden trace digests.  They are computed from the
starter implementation and must keep passing for any optimised version: the
task is to change *how fast* the library runs, never *what* it does.
"""

from __future__ import annotations

import json
import re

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

# Golden digest for ``test_trace_golden_small``; see the scenario in that test.
GOLDEN_TRACE_DIGEST = "f8016450bb1cf72ffa5628a4b89f39d49cc59bdbfe24e1826f500ee1acd7f9d8"
GOLDEN_TRACE_EVENTS = 182


def drive(config: ClusterConfig, ops: list[tuple], ticks: int) -> Cluster:
    """Run ``config`` for ``ticks`` ticks, executing tick-indexed operations."""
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
                    node for node in config.node_ids if cluster.state(node)["role"] != "leader"
                ]
                if len(followers) == len(config.node_ids) - 1 and followers:
                    lagging = followers[0]
                    rest = [node for node in config.node_ids if node != lagging]
                    cluster.partition([[lagging], rest])
                    heal_at = tick + op[1]
            else:
                raise AssertionError(f"unknown test operation: {kind!r}")
    return cluster


def events(cluster: Cluster) -> list[dict]:
    """Parse the trace lines of ``cluster`` into dictionaries."""
    return [json.loads(line) for line in cluster.trace_lines()]


def event_types(cluster: Cluster) -> dict[str, int]:
    """Count trace events by ``ev`` name."""
    counts: dict[str, int] = {}
    for item in events(cluster):
        counts[item["ev"]] = counts.get(item["ev"], 0) + 1
    return counts


def apply_events(cluster: Cluster, node_id: str) -> list[dict]:
    """Return the ``apply`` events of one node in trace order."""
    return [item for item in events(cluster) if item["ev"] == "apply" and item["node"] == node_id]


def read_events(cluster: Cluster) -> list[dict]:
    """Return all terminal ``read`` events in trace order."""
    return [item for item in events(cluster) if item["ev"] == "read"]


def base_config(**overrides: object) -> ClusterConfig:
    """Return a fast, deterministic 5-node configuration with overrides."""
    defaults: dict[str, object] = {
        "seed": 101,
        "election_timeout": (15, 30),
        "heartbeat_interval": 10,
        "max_entries_per_append": 64,
        "snapshot_interval": 0,
        "latency": 2,
        "read_timeout": 40,
    }
    defaults.update(overrides)
    return ClusterConfig(**defaults)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# configuration, commands and the public API surface
# ---------------------------------------------------------------------------


def test_config_validation() -> None:
    """ClusterConfig rejects invalid values and accepts the defaults."""
    ClusterConfig().validate()
    bad = [
        {"node_ids": ()},
        {"node_ids": ("n1", "n1")},
        {"node_ids": ("n1", "")},
        {"election_timeout": (5, 3)},
        {"election_timeout": (0, 3)},
        {"heartbeat_interval": 0},
        {"max_entries_per_append": 0},
        {"snapshot_interval": -1},
        {"latency": 0},
        {"read_timeout": 0},
    ]
    for overrides in bad:
        with pytest.raises(ConfigError):
            ClusterConfig(**overrides)  # type: ignore[arg-type]
        with pytest.raises(ConfigError):
            Cluster(ClusterConfig(**overrides))  # type: ignore[arg-type]


def test_invalid_commands_and_nodes_raise() -> None:
    """Malformed commands and unknown nodes raise explicit errors."""
    cluster = Cluster(base_config())
    cluster.run(40)
    for command in ("SET a", "ADD a x", "DEL", "get a", "SET a  b", "NOP", ""):
        with pytest.raises(CommandError):
            cluster.propose("n1", command)
    with pytest.raises(NodeNotFoundError):
        cluster.propose("n9", "SET a 1")
    with pytest.raises(NodeNotFoundError):
        cluster.request_read("n9", "a")
    with pytest.raises(NodeNotFoundError):
        cluster.state("n9")
    with pytest.raises(PartitionError):
        cluster.partition([["n1"], ["n2"]])
    with pytest.raises(PartitionError):
        cluster.partition([["n1", "n2", "n3", "n4", "n5", "n1"]])
    with pytest.raises(PartitionError):
        cluster.partition([["n1"], ["n2"], ["n3"], ["n4"], ["n5"], []])


def test_helpers_and_state_digest_are_canonical() -> None:
    """state_digest is order-independent and stable; known values are pinned."""
    from concord import stable_hash

    assert state_digest({}) == "44136fa355b3678a"
    assert state_digest({"a": "1"}) == "9afeb0f2b203f254"
    assert state_digest({"b": "2", "a": "1"}) == "21f76dfbfe6dfe21"
    assert state_digest({"b": "2", "a": "1"}) == state_digest({"a": "1", "b": "2"})
    assert state_digest({"a": "1", "b": "2"}) != state_digest({"a": "1", "b": "3"})
    assert stable_hash(1, "n1", 2) == 17666422251225187298
    assert stable_hash(1, "n2", 2) == 4629277348660376237
    assert stable_hash(1, "n1", 2) != stable_hash(1, "n2", 2)


def test_initial_state_and_leader_election() -> None:
    """All nodes start as followers and elect exactly one leader with a no-op."""
    config = base_config()
    cluster = Cluster(config)
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["role"] == "follower"
        assert state["term"] == 0
        assert state["leader"] is None
        assert state["commit_index"] == 0
        assert state["last_log_index"] == 0
        assert state["kv"] == {}
    assert cluster.leader() is None
    cluster.run(60)
    leader = cluster.leader()
    assert leader is not None
    states = [cluster.state(node) for node in config.node_ids]
    assert sum(1 for state in states if state["role"] == "leader") == 1
    assert {state["leader"] for state in states} == {leader}
    assert len({state["term"] for state in states}) == 1
    leader_state = cluster.state(leader)
    assert leader_state["commit_index"] == 1
    assert leader_state["last_applied"] == 1
    assert leader_state["last_log_index"] == 1
    assert leader_state["kv"] == {}
    applies = apply_events(cluster, leader)
    assert [item["index"] for item in applies] == [1]
    assert applies[0]["command"] == NOP_COMMAND
    assert applies[0]["result"] is None


def test_leader_propose_replicates_and_reads() -> None:
    """Proposals on the leader replicate, commit, apply and become readable."""
    config = base_config()
    ops = [
        (50, "propose_leader", "SET greeting hello"),
        (52, "propose_leader", "ADD counter 2"),
        (54, "propose_leader", "DEL greeting"),
    ]
    cluster = drive(config, ops, 100)
    leader = cluster.leader()
    assert leader is not None
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["kv"] == {"counter": 2}
        assert state["last_applied"] == state["commit_index"] == 4
        assert state["leader"] == leader
    results = cluster.summary()["client_results"]
    assert [item["ok"] for item in results] == [True, True, True]
    assert [item["index"] for item in results] == [2, 3, 4]
    assert all(item["term"] == 1 and item["node"] == leader for item in results)
    seq = cluster.request_read(leader, "counter")
    cluster.run(10)
    result = cluster.read_result(seq)
    assert result is not None and result["status"] == "ok"
    assert result["value"] == 2
    assert result["read_index"] == 4
    assert result["leader"] == leader


def test_command_semantics_and_apply_results() -> None:
    """SET/ADD/DEL results follow the state-machine contract exactly."""
    config = base_config(election_timeout=(8, 14), heartbeat_interval=5, snapshot_interval=0)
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
    ]
    ops = [(30 + 2 * index, "propose_leader", command) for index, command in enumerate(commands)]
    cluster = drive(config, ops, 110)
    leader = cluster.leader()
    assert leader is not None
    for node in config.node_ids:
        assert cluster.state(node)["kv"] == {"b": 5}
    applied = apply_events(cluster, leader)
    assert [item["command"] for item in applied] == [NOP_COMMAND] + commands
    assert [item["result"] for item in applied] == [
        None,
        None,
        2,
        5,
        None,
        3,
        3,
        None,
        2,
        1,
        1,
    ]


def test_follower_propose_and_read_are_redirected() -> None:
    """Followers answer proposals and reads with not_leader and the leader hint."""
    config = base_config()
    cluster = Cluster(config)
    cluster.run(60)
    leader = cluster.leader()
    assert leader is not None
    follower = next(node for node in config.node_ids if node != leader)
    result = cluster.propose(follower, "SET x 1")
    assert result["ok"] is False
    assert result["error"] == "not_leader"
    assert result["leader"] == leader
    seq = cluster.request_read(follower, "x")
    read = cluster.read_result(seq)
    assert read is not None
    assert read["status"] == "not_leader"
    assert read["leader"] == leader
    assert cluster.state(follower)["kv"] == {}


# ---------------------------------------------------------------------------
# quorum safety, elections and conflict truncation
# ---------------------------------------------------------------------------


def test_quorum_commit_requires_majority() -> None:
    """A leader with only one follower cannot commit; the entry commits after heal."""
    config = base_config(heartbeat_interval=10, election_timeout=(15, 30))
    ops = [
        (61, "partition_leader_plus_one", 12),
        (62, "propose_leader", "SET lonely yes"),
        (63, "read_leader", "lonely"),
    ]
    cluster = drive(config, ops, 72)
    leader = cluster.leader()
    assert leader is not None
    assert cluster.state(leader)["commit_index"] == 1
    assert cluster.state(leader)["kv"] == {}
    assert cluster.state(leader)["last_log_index"] == 2
    summary = cluster.summary()
    assert summary["read_results"] == []
    assert len(summary["pending_reads"]) == 1
    cluster.heal()
    cluster.run(80)
    final_kvs = {node: cluster.state(node)["kv"] for node in config.node_ids}
    assert len(set(json.dumps(kv, sort_keys=True) for kv in final_kvs.values())) == 1
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["last_applied"] == state["commit_index"]
    read = read_events(cluster)
    assert read and read[0]["status"] in {"timeout", "not_leader"}
    assert read[0].get("value") != "yes"


def test_election_restriction_preserves_committed_entries() -> None:
    """A stale isolated follower cannot win and committed entries are never lost."""
    config = base_config(heartbeat_interval=8, election_timeout=(12, 24))
    ops = [
        (52, "partition_follower_alone", 100),
        (58, "propose_leader", "SET sentinel one"),
        (60, "propose_leader", "SET sentinel two"),
        (62, "propose_leader", "ADD counter 1"),
        (64, "propose_leader", "ADD counter 1"),
    ]
    cluster = drive(config, ops, 300)
    assert cluster.leader() is not None
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["role"] in ("leader", "follower")
        assert state["kv"] == {"sentinel": "two", "counter": 2}
        assert state["last_applied"] == state["commit_index"]
        assert state["last_applied"] >= 5
    seq = cluster.request_read(cluster.leader(), "sentinel")
    cluster.run(10)
    result = cluster.read_result(seq)
    assert result is not None and result["status"] == "ok" and result["value"] == "two"


def test_conflicting_uncommitted_log_is_truncated() -> None:
    """An isolated old leader's uncommitted entries are replaced after healing."""
    config = base_config(
        election_timeout=(18, 30),
        heartbeat_interval=8,
        snapshot_interval=10,
        latency=1,
    )
    ops: list[tuple] = [
        (51, "partition_leader", 120),
        (53, "propose_leader", "SET ghost0 yes"),
        (56, "propose_leader", "SET ghost1 yes"),
        (59, "propose_leader", "SET ghost2 yes"),
        (62, "propose_leader", "SET ghost3 yes"),
        (86, "propose_leader", "SET real0 yes"),
        (90, "propose_leader", "SET real1 yes"),
        (94, "propose_leader", "SET real2 yes"),
        (98, "propose_leader", "ADD counter 3"),
    ]
    cluster = drive(config, ops, 320)
    leader = cluster.leader()
    assert leader is not None
    expected = {"real0": "yes", "real1": "yes", "real2": "yes", "counter": 3}
    kvs = {node: cluster.state(node)["kv"] for node in config.node_ids}
    assert all(kv == expected for kv in kvs.values()), kvs
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["last_applied"] == state["commit_index"]
        assert state["last_log_index"] == state["last_applied"]
    for ghost in ("ghost0", "ghost1", "ghost2", "ghost3"):
        assert ghost not in kvs[leader]


def test_snapshot_install_for_lagging_follower() -> None:
    """A follower that missed many compactions catches up via InstallSnapshot."""
    config = base_config(
        election_timeout=(8, 16),
        heartbeat_interval=6,
        snapshot_interval=6,
        latency=1,
        read_timeout=30,
    )
    ops: list[tuple] = [(31, "partition_follower_alone", 150)]
    for index in range(30):
        ops.append((40 + 2 * index, "propose_leader", f"ADD counter {index % 3 + 1}"))
    cluster = drive(config, ops, 300)
    counts = event_types(cluster)
    assert counts.get("install", 0) >= 1, "expected at least one InstallSnapshot"
    assert counts.get("snapshot", 0) >= 3
    leader = cluster.leader()
    assert leader is not None
    leader_kv = cluster.state(leader)["kv"]
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["kv"] == leader_kv
        assert state["last_applied"] == state["commit_index"]
        assert state["snapshot_index"] >= 6
    installs = [item for item in events(cluster) if item["ev"] == "install"]
    assert all(item["last_index"] >= 6 for item in installs)


def test_snapshot_compaction_bounds_log_and_digest() -> None:
    """Snapshots bound the live log and record the correct applied-state digest."""
    config = base_config(
        node_ids=("n1", "n2", "n3"),
        election_timeout=(8, 14),
        heartbeat_interval=5,
        snapshot_interval=5,
        latency=1,
    )
    ops = [(30 + 2 * index, "propose_leader", f"SET k{index % 4} v{index}") for index in range(25)]
    cluster = drive(config, ops, 140)
    leader = cluster.leader()
    assert leader is not None
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["snapshot_index"] >= 20
        assert state["last_log_index"] - state["snapshot_index"] <= 5
        assert state["last_applied"] == state["commit_index"]
    replay: dict[str, dict[str, object]] = {node: {} for node in config.node_ids}
    for item in events(cluster):
        if item["ev"] == "apply" and item["command"] != NOP_COMMAND:
            _apply_public(replay[item["node"]], item["command"])
        elif item["ev"] == "snapshot":
            assert item["state_digest"] == state_digest(replay[item["node"]])


def _apply_public(kv: dict[str, object], command: str) -> None:
    """Minimal independent re-implementation of the state machine for replay checks."""
    parts = command.split(" ")
    if parts[0] == "SET":
        kv[parts[1]] = parts[2]
    elif parts[0] == "ADD":
        previous = kv.get(parts[1], 0)
        if not isinstance(previous, int):
            previous = 0
        kv[parts[1]] = previous + int(parts[2])
    elif parts[0] == "DEL":
        kv.pop(parts[1], None)


def test_batch_catch_up_respects_max_entries_per_append() -> None:
    """Catch-up uses several bounded AppendEntries batches and converges."""
    config = base_config(
        election_timeout=(8, 16),
        heartbeat_interval=6,
        max_entries_per_append=2,
        snapshot_interval=0,
        latency=1,
    )
    ops: list[tuple] = [(31, "partition_follower_alone", 100)]
    for index in range(20):
        ops.append((40 + 2 * index, "propose_leader", "ADD counter 1"))
    cluster = drive(config, ops, 220)
    leader = cluster.leader()
    assert leader is not None
    for node in config.node_ids:
        assert cluster.state(node)["kv"] == {"counter": 20}
    for item in events(cluster):
        if item["ev"] == "send" and item["msg"]["rpc"] == "AppendEntries":
            assert len(item["msg"]["entries"]) <= 2


# ---------------------------------------------------------------------------
# linearizable reads
# ---------------------------------------------------------------------------


def test_read_on_isolated_leader_times_out_without_ok() -> None:
    """An isolated leader must not serve reads; the read times out and no ghost commits."""
    config = base_config(
        election_timeout=(12, 24),
        heartbeat_interval=8,
        read_timeout=25,
        latency=1,
    )
    ops = [
        (58, "propose_leader", "SET sentinel ready"),
        (61, "partition_leader", 70),
        (62, "propose_leader", "SET ghost hidden"),
        (63, "read_leader", "sentinel"),
        (64, "read_leader", "ghost"),
    ]
    cluster = drive(config, ops, 90)
    reads = read_events(cluster)
    assert len(reads) == 2
    assert {item["status"] for item in reads} == {"timeout"}
    assert all("value" not in item for item in reads)
    assert all(item["read_index"] == 2 for item in reads)
    # Heal, wait for the majority's leader to win, then the ghost entry is gone.
    cluster.heal()
    cluster.run(160)
    leader = cluster.leader()
    assert leader is not None
    for node in config.node_ids:
        assert cluster.state(node)["kv"] == {"sentinel": "ready"}
    seq = cluster.request_read(leader, "sentinel")
    cluster.run(10)
    result = cluster.read_result(seq)
    assert result is not None and result["status"] == "ok" and result["value"] == "ready"


def test_read_barrier_needs_majority_confirmation() -> None:
    """A read initiated while only two nodes are reachable waits, times out, then recovers."""
    config = base_config(
        election_timeout=(12, 24), heartbeat_interval=8, read_timeout=10, latency=1
    )
    ops: list[tuple] = [
        (58, "propose_leader", "SET a 1"),
        (61, "partition_leader_plus_one", 12),
        (62, "read_leader", "a"),
        (85, "read_leader", "a"),
    ]
    cluster = drive(config, ops, 110)
    reads = read_events(cluster)
    assert len(reads) == 2
    assert reads[0]["status"] == "timeout"
    assert reads[0]["node"] is not None
    assert reads[1]["status"] == "ok"
    assert reads[1]["value"] == "1"
    assert reads[0]["tick"] == 72
    assert reads[1]["read_index"] >= 1


def test_read_not_ready_immediately_after_election() -> None:
    """Reads issued before the leader's no-op commits answer not_ready, never stale data."""
    config = base_config(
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
    ]
    ops += [(tick, "read_leader", "x") for tick in range(6, 48)]
    ops += [(30, "propose_leader", "SET x 7")]
    cluster = drive(config, ops, 90)
    statuses = {item["status"] for item in read_events(cluster)}
    assert "not_leader" in statuses
    assert statuses <= {"not_leader", "not_ready", "ok"}
    assert "not_ready" in statuses, "expected at least one read inside the no-op window"
    assert "ok" in statuses
    ok_values = [item["value"] for item in read_events(cluster) if item["status"] == "ok"]
    assert set(ok_values) <= {None, "7"}
    leader = cluster.leader()
    assert leader is not None
    assert cluster.state(leader)["kv"] == {"x": "7"}
    # Every not_ready read was answered by a leader whose no-op was not committed yet.
    for item in read_events(cluster):
        if item["status"] == "not_ready":
            assert item["leader"] == item["node"]


# ---------------------------------------------------------------------------
# trace contract, determinism and summary
# ---------------------------------------------------------------------------


def golden_scenario() -> tuple[ClusterConfig, list[tuple], int]:
    """Return the fixed small scenario used by the golden trace test."""
    config = ClusterConfig(
        node_ids=("n1", "n2", "n3"),
        seed=7,
        election_timeout=(8, 14),
        heartbeat_interval=5,
        max_entries_per_append=2,
        snapshot_interval=6,
        latency=1,
        read_timeout=10,
    )
    ops: list[tuple] = [
        (30 + 2 * index, "propose_leader", f"ADD k{index % 3} {index % 4 + 1}")
        for index in range(6)
    ]
    ops += [
        (28, "read_leader", "k0"),
        (44, "read_leader", "k1"),
        (48, "partition_leader", 18),
        (52, "propose_leader", "SET ghost no"),
        (54, "propose_leader", "ADD k0 1"),
        (60, "read_leader", "k0"),
    ]
    return config, ops, 110


def test_trace_golden_small() -> None:
    """The golden scenario produces the exact same trace and state as the baseline."""
    config, ops, ticks = golden_scenario()
    cluster = drive(config, ops, ticks)
    summary = cluster.summary()
    assert summary["trace_digest"] == GOLDEN_TRACE_DIGEST
    assert summary["trace_events"] == GOLDEN_TRACE_EVENTS
    assert cluster.trace_digest() == summary["trace_digest"]
    assert len(cluster.trace_lines()) == summary["trace_events"]
    for node in ("n1", "n2", "n3"):
        assert summary["final_states"][node]["kv"] == {"k0": 5, "k1": 3, "k2": 5}
    assert [item["status"] for item in summary["read_results"]] == ["ok", "ok", "not_leader"]
    assert summary["pending_reads"] == []
    assert len(summary["client_results"]) == 8


def test_trace_is_deterministic_across_runs() -> None:
    """Two fresh clusters with the same scenario produce identical traces and summaries."""
    config, ops, ticks = golden_scenario()
    first = drive(config, ops, ticks)
    second = drive(config, ops, ticks)
    assert first.trace_lines() == second.trace_lines()
    assert first.summary() == second.summary()


def test_trace_event_shapes_and_summary_fields() -> None:
    """Every trace line is canonical JSON with the documented event shape."""
    config, ops, ticks = golden_scenario()
    cluster = drive(config, ops, ticks)
    allowed = {
        "send",
        "role",
        "apply",
        "snapshot",
        "install",
        "read",
        "client",
        "partition",
        "heal",
    }
    for line in cluster.trace_lines():
        item = json.loads(line)
        assert item["ev"] in allowed
        assert isinstance(item["tick"], int)
        if item["ev"] == "send":
            assert set(item) == {"ev", "tick", "seq", "src", "dst", "due", "msg"}
            assert isinstance(item["msg"], dict) and "rpc" in item["msg"]
        elif item["ev"] == "client":
            assert {"tick", "node", "command", "ok"} <= set(item)
        elif item["ev"] == "read":
            assert {"tick", "node", "seq", "key", "status"} <= set(item)
            assert item["status"] in {"ok", "not_leader", "not_ready", "timeout"}
        elif item["ev"] in ("apply", "snapshot", "install", "role"):
            assert "node" in item
    summary = cluster.summary()
    assert set(summary) == {
        "config",
        "ticks",
        "trace_digest",
        "trace_events",
        "messages_sent",
        "messages_delivered",
        "messages_dropped",
        "client_results",
        "read_results",
        "pending_reads",
        "final_states",
    }
    assert re.fullmatch(r"[0-9a-f]{64}", summary["trace_digest"])
    assert summary["ticks"] == ticks
    assert summary["client_results"]
    assert summary["read_results"] == sorted(summary["read_results"], key=lambda item: item["seq"])
    assert summary["pending_reads"] == sorted(
        summary["pending_reads"], key=lambda item: item["seq"]
    )
    for node in config.node_ids:
        state = summary["final_states"][node]
        assert {
            "node",
            "role",
            "term",
            "leader",
            "voted_for",
            "commit_index",
            "last_applied",
            "last_log_index",
            "last_log_term",
            "snapshot_index",
            "snapshot_term",
            "kv",
        } == set(state)


def test_partition_drops_are_recorded_in_trace() -> None:
    """Messages across a partition are recorded with ``due: null`` and never delivered."""
    config = base_config(election_timeout=(8, 14), heartbeat_interval=5, latency=1)
    ops = [
        (30, "partition", [["n1"], ["n2", "n3", "n4", "n5"]]),
        (45, "heal"),
    ]
    cluster = drive(config, ops, 70)
    summary = cluster.summary()
    assert summary["messages_dropped"] > 0
    dropped = [item for item in events(cluster) if item["ev"] == "send" and item["due"] is None]
    assert dropped and all(item["due"] is None for item in dropped)
    in_flight = [
        item
        for item in events(cluster)
        if item["ev"] == "send" and item["due"] is not None and item["due"] > 70
    ]
    assert summary["messages_sent"] == summary["messages_delivered"] + summary[
        "messages_dropped"
    ] + len(in_flight)
    assert any(item["ev"] == "partition" for item in events(cluster))
    assert any(item["ev"] == "heal" for item in events(cluster))
    # Every dropped message was sent across the partition boundary.
    for item in dropped:
        assert (item["src"] == "n1") != (item["dst"] == "n1")
