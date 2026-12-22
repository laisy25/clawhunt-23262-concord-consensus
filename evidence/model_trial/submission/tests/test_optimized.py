"""Regression tests for the optimised CONCORD implementation.

The tests drive the library exclusively through its public API and pin the
protocol semantics that the performance work must preserve: quorum commit
safety, election completeness, conflict truncation, snapshots and
InstallSnapshot, linearizable ReadIndex reads, command/state-machine
behaviour, and the canonical trace/state invariants.
"""

from __future__ import annotations

import json

import pytest

from concord import (
    NOP_COMMAND,
    Cluster,
    ClusterConfig,
    CommandError,
    Entry,
    LogError,
    NodeNotFoundError,
    PartitionError,
    ReplicatedLog,
    state_digest,
)

GOLDEN_TRACE_DIGEST = "4888ff1625067a0c4c791346c7ed55c4d9015cd32fbf06e3f7ff208d6f426542"
GOLDEN_TRACE_EVENTS = 1205


def _drive(
    config: ClusterConfig,
    ops: list[tuple],
    ticks: int,
    meta: dict[str, str | None] | None = None,
) -> Cluster:
    """Run ``config`` for ``ticks`` ticks, executing tick-indexed operations."""
    cluster = Cluster(config)
    by_tick: dict[int, list[tuple]] = {}
    for op in ops:
        by_tick.setdefault(op[0], []).append(op[1:])
    heal_at: int | None = None
    isolated: str | None = None
    first_partitioned: str | None = None
    for tick in range(1, ticks + 1):
        cluster.tick()
        if heal_at is not None and tick >= heal_at:
            cluster.heal()
            heal_at = None
        for op in by_tick.get(tick, ()):
            kind = op[0]
            leader = cluster.leader()
            if kind == "propose_leader":
                if leader is not None:
                    cluster.propose(leader, op[1])
            elif kind == "propose_node":
                cluster.propose(op[1], op[2])
            elif kind == "propose_isolated":
                if isolated is not None:
                    cluster.propose(isolated, op[1])
            elif kind == "read_leader":
                if leader is not None:
                    cluster.request_read(leader, op[1])
            elif kind == "read_isolated":
                if isolated is not None:
                    cluster.request_read(isolated, op[1])
            elif kind == "read":
                cluster.request_read(op[1], op[2])
            elif kind == "partition_leader":
                if leader is not None:
                    rest = [node for node in config.node_ids if node != leader]
                    cluster.partition([[leader], rest])
                    isolated = leader
                    first_partitioned = first_partitioned or leader
                    heal_at = tick + op[1]
            elif kind == "partition_leader_plus_one":
                if leader is not None:
                    rest = [node for node in config.node_ids if node != leader]
                    cluster.partition([[leader, rest[0]], rest[1:]])
                    isolated = leader
                    first_partitioned = first_partitioned or leader
                    heal_at = tick + op[1]
            elif kind == "partition_follower_alone":
                followers = [
                    node for node in config.node_ids if cluster.state(node)["role"] != "leader"
                ]
                if len(followers) == len(config.node_ids) - 1 and followers:
                    lagging = followers[0]
                    rest = [node for node in config.node_ids if node != lagging]
                    cluster.partition([[lagging], rest])
                    isolated = lagging
                    first_partitioned = first_partitioned or lagging
                    heal_at = tick + op[1]
            elif kind == "heal":
                cluster.heal()
                heal_at = None
            else:
                raise AssertionError(f"unknown test operation: {kind!r}")
    if meta is not None:
        meta["isolated"] = isolated
        meta["first_partitioned"] = first_partitioned
    return cluster


def _events(cluster: Cluster) -> list[dict]:
    """Parse the canonical trace lines into dictionaries."""
    return [json.loads(line) for line in cluster.trace_lines()]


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


def test_quorum_commit_requires_majority() -> None:
    """A leader that can reach only one peer must not commit client entries."""
    config = ClusterConfig(
        node_ids=("n1", "n2", "n3", "n4", "n5"),
        seed=901,
        election_timeout=(8, 16),
        heartbeat_interval=5,
        max_entries_per_append=4,
        snapshot_interval=0,
        latency=1,
        read_timeout=8,
    )
    meta: dict[str, str | None] = {}
    ops = [
        (55, "partition_leader_plus_one", 35),
        (61, "propose_isolated", "SET lonely yes"),
        (63, "read_isolated", "lonely"),
    ]
    cluster = _drive(config, ops, 180, meta)
    old_leader = meta["isolated"]
    assert old_leader is not None
    events = _events(cluster)
    summary = cluster.summary()
    assert summary["pending_reads"] == []
    assert len(summary["read_results"]) == 1
    read = summary["read_results"][0]
    assert read["status"] == "timeout"
    assert read["leader"] == old_leader
    assert read["read_index"] == 1
    assert read["tick"] == 71
    assert "value" not in read
    assert summary["messages_dropped"] > 0
    assert not [item for item in events if item["ev"] == "apply" and item["command"] != NOP_COMMAND]
    ok_results = [item for item in summary["client_results"] if item["ok"]]
    assert len(ok_results) == 1
    assert ok_results[0]["node"] == old_leader
    assert ok_results[0]["index"] == 2 and ok_results[0]["term"] == 1
    leader = cluster.leader()
    assert leader is not None and leader != old_leader
    leaders = [node for node in config.node_ids if cluster.state(node)["role"] == "leader"]
    assert leaders == [leader]
    for node in config.node_ids:
        node_state = cluster.state(node)
        assert node_state["kv"] == {}
        assert node_state["commit_index"] == 2
        assert node_state["last_applied"] == 2
        assert node_state["last_log_index"] == 2
        assert node_state["last_log_term"] == 2
    assert cluster.state(old_leader)["role"] == "follower"


def test_truncates_conflicting_suffix_after_leader_failover() -> None:
    """Uncommitted entries from an isolated old leader are replaced after healing."""
    config = ClusterConfig(
        node_ids=("n1", "n2", "n3"),
        seed=777,
        election_timeout=(8, 14),
        heartbeat_interval=5,
        max_entries_per_append=2,
        snapshot_interval=0,
        latency=1,
        read_timeout=10,
    )
    meta: dict[str, str | None] = {}
    ops: list[tuple] = [
        (50, "partition_leader", 80),
        (60, "propose_isolated", "SET ghost0 yes"),
        (64, "propose_isolated", "SET ghost1 yes"),
        (68, "propose_isolated", "SET ghost2 yes"),
        (85, "propose_leader", "SET real0 yes"),
        (89, "propose_leader", "ADD counter 3"),
        (93, "propose_leader", "SET real1 yes"),
        (112, "read_leader", "real0"),
    ]
    cluster = _drive(config, ops, 260, meta)
    old_leader = meta["isolated"]
    assert old_leader is not None
    expected = {"real0": "yes", "real1": "yes", "counter": 3}
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["kv"] == expected
        assert state["last_applied"] == state["commit_index"]
        assert state["last_log_index"] == state["last_applied"]
    for ghost in ("ghost0", "ghost1", "ghost2"):
        assert ghost not in cluster.state(old_leader)["kv"]
    leader = cluster.leader()
    assert leader is not None and leader != old_leader
    assert cluster.state(leader)["term"] >= 2
    assert cluster.state(old_leader)["role"] == "follower"
    summary = cluster.summary()
    ghost_results = summary["client_results"][:3]
    assert all(item["ok"] for item in ghost_results)
    assert [item["term"] for item in ghost_results] == [1, 1, 1]
    assert [item["index"] for item in ghost_results] == [2, 3, 4]
    ok_reads = [item for item in summary["read_results"] if item["status"] == "ok"]
    assert ok_reads and ok_reads[-1]["value"] == "yes"


def test_snapshot_install_and_state_digest_replay() -> None:
    """A lagging follower catches up through InstallSnapshot and snapshots replay."""
    config = ClusterConfig(
        node_ids=("n1", "n2", "n3"),
        seed=555,
        election_timeout=(8, 14),
        heartbeat_interval=5,
        max_entries_per_append=2,
        snapshot_interval=5,
        latency=1,
        read_timeout=20,
    )
    ops: list[tuple] = [(34, "partition_follower_alone", 130)]
    for index in range(32):
        ops.append((40 + 2 * index, "propose_leader", f"ADD counter {index % 5 + 1}"))
    cluster = _drive(config, ops, 280)
    events = _events(cluster)
    counts: dict[str, int] = {}
    for item in events:
        counts[item["ev"]] = counts.get(item["ev"], 0) + 1
    assert counts.get("snapshot", 0) >= 3
    assert counts.get("install", 0) >= 1
    replay: dict[str, dict[str, object]] = {node: {} for node in config.node_ids}
    installed: dict[str, bool] = {node: False for node in config.node_ids}
    for item in events:
        if item["ev"] == "apply" and item["command"] != NOP_COMMAND:
            _apply_public(replay[item["node"]], item["command"])
        elif item["ev"] == "snapshot":
            assert item["state_digest"] == state_digest(replay[item["node"]])
        elif item["ev"] == "install":
            installed[item["node"]] = True
            assert item["last_index"] >= 5
            assert item["last_term"] >= 1
    expected = {"counter": 93}
    assert any(installed.values())
    for node in config.node_ids:
        state = cluster.state(node)
        assert state["kv"] == expected
        assert state["last_applied"] == state["commit_index"]
        assert state["snapshot_index"] >= 15
        assert state["last_log_index"] - state["snapshot_index"] <= 5
        if not installed[node]:
            assert replay[node] == expected
    assert len([node for node in config.node_ids if cluster.state(node)["role"] == "leader"]) == 1


def test_read_not_ready_and_follower_redirect() -> None:
    """A fresh leader answers not_ready until its no-op commits and redirects followers."""
    contract = ClusterConfig(
        node_ids=("n1", "n2", "n3"),
        seed=333,
        election_timeout=(8, 14),
        heartbeat_interval=5,
        max_entries_per_append=4,
        snapshot_interval=0,
        latency=1,
        read_timeout=20,
    )
    fresh = Cluster(contract)
    leader: str | None = None
    for _ in range(40):
        fresh.tick()
        leader = fresh.leader()
        if leader is not None:
            break
    assert leader is not None
    ready_seq = fresh.request_read(leader, "x")
    ready = fresh.read_result(ready_seq)
    assert ready is not None
    assert ready["status"] == "not_ready"
    assert ready["leader"] == leader
    fresh.run(20)
    seq = fresh.request_read(leader, "x")
    fresh.run(5)
    result = fresh.read_result(seq)
    assert result is not None and result["status"] == "ok"
    assert result["value"] is None
    assert result["read_index"] >= 1
    follower = next(node for node in contract.node_ids if node != leader)
    redirect_seq = fresh.request_read(follower, "x")
    redirect = fresh.read_result(redirect_seq)
    assert redirect is not None
    assert redirect["status"] == "not_leader"
    assert redirect["leader"] == leader


def test_isolated_leader_read_times_out() -> None:
    """An isolated leader's reads wait for a majority and time out without stale values."""
    config = ClusterConfig(
        node_ids=("n1", "n2", "n3", "n4", "n5"),
        seed=1234,
        election_timeout=(8, 16),
        heartbeat_interval=5,
        max_entries_per_append=4,
        snapshot_interval=0,
        latency=1,
        read_timeout=8,
    )
    meta: dict[str, str | None] = {}
    ops = [
        (30, "propose_leader", "SET base 1"),
        (55, "partition_leader_plus_one", 36),
        (61, "propose_isolated", "SET ghost yes"),
        (63, "read_isolated", "ghost"),
        (64, "read_isolated", "base"),
        (88, "read_isolated", "base"),
        (100, "read_leader", "base"),
        (140, "partition_leader", 100),
        (152, "read_isolated", "base"),
    ]
    cluster = _drive(config, ops, 158, meta)
    first_isolated = meta["first_partitioned"]
    assert first_isolated is not None
    summary = cluster.summary()
    results = summary["read_results"]
    assert [item["seq"] for item in results] == sorted(item["seq"] for item in results)
    timeouts = [item for item in results if item["status"] == "timeout"]
    assert len(timeouts) >= 2
    assert all(item["read_index"] == 2 for item in timeouts[:2])
    assert all(item["leader"] == first_isolated for item in timeouts[:2])
    assert all("value" not in item for item in timeouts)
    late = results[2]
    assert late["status"] == "not_leader"
    assert "value" not in late
    assert len(summary["pending_reads"]) == 1
    pending = summary["pending_reads"][0]
    assert pending["key"] == "base"
    assert pending["request_tick"] == 152
    assert pending["confirmed"] is False
    assert pending["read_index"] == 3
    assert pending["node"] == meta["isolated"]
    ok_reads = [item for item in results if item["status"] == "ok"]
    assert len(ok_reads) == 1
    assert ok_reads[0]["value"] == "1"
    assert ok_reads[0]["read_index"] == 3
    assert all(item["value"] != "yes" for item in ok_reads)
    for node in config.node_ids:
        assert cluster.state(node)["kv"] == {"base": "1"}
        assert cluster.state(node)["last_applied"] == cluster.state(node)["commit_index"]


def test_commands_state_machine_and_api_errors() -> None:
    """SET/ADD/DEL results, non-int ADD reset, validation errors and redirects."""
    config = ClusterConfig(
        node_ids=("n1", "n2", "n3", "n4", "n5"),
        seed=2468,
        election_timeout=(8, 14),
        heartbeat_interval=5,
        max_entries_per_append=4,
        snapshot_interval=0,
        latency=1,
        read_timeout=20,
    )
    cluster = Cluster(config)
    cluster.run(70)
    leader = cluster.leader()
    assert leader is not None
    follower = next(node for node in config.node_ids if node != leader)
    commands = [
        "SET a 1",
        "ADD a 2",
        "ADD b 5",
        "SET c hello",
        "ADD c 3",
        "DEL c",
        "DEL missing",
    ]
    results = [cluster.propose(leader, command) for command in commands]
    assert [item["ok"] for item in results] == [True] * len(commands)
    assert [item["index"] for item in results] == [2, 3, 4, 5, 6, 7, 8]
    cluster.run(20)
    for node in config.node_ids:
        assert cluster.state(node)["kv"] == {"a": 2, "b": 5}
        assert cluster.state(node)["last_applied"] == cluster.state(node)["commit_index"]
    applied = [item for item in _events(cluster) if item["ev"] == "apply"]
    leader_applied = [item for item in applied if item["node"] == leader]
    assert [item["command"] for item in leader_applied] == [NOP_COMMAND] + commands
    assert [item["result"] for item in leader_applied] == [None, None, 2, 5, None, 3, 3, None]
    trace_before = cluster.trace_lines()
    client_before = len(cluster.summary()["client_results"])
    for bad in ("SET a", "ADD a x", "DEL", "NOP", "SET a  b", ""):
        with pytest.raises(CommandError):
            cluster.propose(leader, bad)
    assert cluster.trace_lines() == trace_before
    assert len(cluster.summary()["client_results"]) == client_before
    with pytest.raises(NodeNotFoundError):
        cluster.propose("n9", "SET a 1")
    with pytest.raises(NodeNotFoundError):
        cluster.request_read("n9", "a")
    with pytest.raises(NodeNotFoundError):
        cluster.state("n9")
    with pytest.raises(PartitionError):
        cluster.partition([["n1"], ["n2"]])
    redirected = cluster.propose(follower, "SET a 9")
    assert redirected["ok"] is False
    assert redirected["error"] == "not_leader"
    assert redirected["leader"] == leader
    assert cluster.state(follower)["kv"] == {"a": 2, "b": 5}
    assert not [item for item in _events(cluster) if item["ev"] == "snapshot"]


def test_replicated_log_index_and_term_lookup() -> None:
    """Log lookups, suffix extraction, truncation and snapshot compaction stay exact."""
    log = ReplicatedLog()
    entries = [Entry(index=i, term=(i + 1) // 2, command=f"SET k{i} v{i}") for i in range(1, 7)]
    for entry in entries:
        log.append(entry)
    assert log.last_index() == 6
    assert log.last_term() == 3
    assert [log.entry_at(i).command for i in range(1, 7)] == [f"SET k{i} v{i}" for i in range(1, 7)]
    assert [log.term_at(i) for i in range(0, 7)] == [0, 1, 1, 2, 2, 3, 3]
    assert log.first_index_of_term(2) == 3
    assert log.last_index_of_term(2) == 4
    assert [entry.index for entry in log.suffix(2, 5)] == [2, 3, 4, 5]
    assert [entry.index for entry in log.suffix(0, 2)] == [1, 2]
    assert [entry.index for entry in log.suffix(5, 99)] == [5, 6]
    assert log.suffix(7, 9) == []
    with pytest.raises(KeyError):
        log.entry_at(7)
    with pytest.raises(KeyError):
        log.term_at(7)
    with pytest.raises(KeyError):
        log.first_index_of_term(9)
    with pytest.raises(LogError):
        log.append(Entry(index=8, term=4, command="SET z 1"))
    log.truncate_from(5)
    assert log.last_index() == 4 and log.term_at(4) == 2
    log.compact_to(2, 1)
    assert log.base_index == 2 and log.base_term == 1
    assert log.first_index_of_term(1) == 2
    assert log.last_index_of_term(1) == 2
    assert [entry.index for entry in log.suffix(0, 9)] == [3, 4]
    assert log.term_at(3) == 2
    with pytest.raises(LogError):
        log.truncate_from(2)
    with pytest.raises(LogError):
        log.compact_to(1, 1)
    log.compact_to(4, 2)
    assert log.last_index() == 4 and log.last_term() == 2
    assert log.entries() == []
    assert log.term_at(4) == 2 and log.term_at(0) == 0


def _check_trace_invariants(
    config: ClusterConfig, events: list[dict], expected: dict[str, object]
) -> tuple[dict[str, bool], dict[int, str]]:
    """Replay apply/snapshot/read/role events and check cross-event consistency."""
    replay: dict[str, dict[str, object]] = {node: {} for node in config.node_ids}
    installed: dict[str, bool] = {node: False for node in config.node_ids}
    leaders: dict[int, str] = {}
    for item in events:
        kind = item["ev"]
        if kind == "apply":
            if item["command"] != NOP_COMMAND:
                _apply_public(replay[item["node"]], item["command"])
        elif kind == "install":
            installed[item["node"]] = True
        elif kind == "role" and item["role"] == "leader":
            known = leaders.setdefault(item["term"], item["node"])
            assert known == item["node"]
        elif kind == "snapshot" and not installed[item["node"]]:
            assert item["state_digest"] == state_digest(replay[item["node"]])
        elif kind == "read" and item["status"] == "ok" and not installed[item["node"]]:
            assert item["value"] == replay[item["node"]].get(item["key"])
    for node in config.node_ids:
        if not installed[node]:
            assert replay[node] == expected
    return installed, leaders


def test_golden_trace_and_consistency_invariants() -> None:
    """A mixed failover scenario keeps its exact trace and all cross-event invariants."""
    config = ClusterConfig(
        node_ids=("n1", "n2", "n3", "n4", "n5"),
        seed=20261222,
        election_timeout=(8, 16),
        heartbeat_interval=5,
        max_entries_per_append=3,
        snapshot_interval=8,
        latency=1,
        read_timeout=12,
    )
    ops: list[tuple] = []
    for index in range(36):
        ops.append((30 + 2 * index, "propose_leader", f"ADD k{index % 4} {index % 3 + 1}"))
    for tick in range(28, 190, 17):
        ops.append((tick, "read_leader", f"k{(tick // 17) % 4}"))
    ops += [
        (26, "read", "n2", "k0"),
        (70, "partition_follower_alone", 90),
        (75, "read_leader", "k1"),
        (160, "partition_leader", 60),
        (163, "propose_leader", "SET ghost0 yes"),
        (166, "propose_leader", "SET ghost1 yes"),
        (169, "propose_leader", "ADD k0 100"),
        (172, "read_leader", "ghost0"),
        (240, "heal"),
    ]
    cluster = _drive(config, ops, 320)
    summary = cluster.summary()
    assert summary["trace_digest"] == GOLDEN_TRACE_DIGEST
    assert summary["trace_events"] == GOLDEN_TRACE_EVENTS
    assert cluster.trace_digest() == GOLDEN_TRACE_DIGEST
    assert len(cluster.trace_lines()) == GOLDEN_TRACE_EVENTS
    events = _events(cluster)
    counts: dict[str, int] = {}
    for item in events:
        counts[item["ev"]] = counts.get(item["ev"], 0) + 1
    assert counts.get("install", 0) >= 1
    assert counts.get("snapshot", 0) >= 3
    read_statuses = {item["status"] for item in events if item["ev"] == "read"}
    assert read_statuses == {"ok", "not_leader", "not_ready", "timeout"}
    expected = {"k0": 18, "k1": 18, "k2": 18, "k3": 18}
    installed, leaders = _check_trace_invariants(config, events, expected)
    leader = cluster.leader()
    assert leader is not None
    final_kv: dict[str, dict[str, object]] = {}
    for node in config.node_ids:
        state = cluster.state(node)
        final_kv[node] = state["kv"]
        assert state["kv"] == expected
        assert state["leader"] == leader
        assert state["last_applied"] == state["commit_index"]
    assert len(set(json.dumps(kv, sort_keys=True) for kv in final_kv.values())) == 1
    assert len(leaders) >= 2
    assert sum(installed.values()) >= 1
    assert [item["status"] for item in summary["read_results"]] == [
        "not_leader",
        "ok",
        "ok",
        "ok",
        "ok",
        "ok",
        "ok",
        "ok",
        "ok",
        "ok",
        "timeout",
        "timeout",
        "not_ready",
    ]
    assert summary["pending_reads"] == []
    assert len(summary["client_results"]) == 39
    assert all(item["ok"] for item in summary["client_results"])
