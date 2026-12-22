"""Scenario runner used by the hidden verifier (subprocess-isolated).

Usage::

    python scenario_runner.py --package-parent <dir> --mode cases --out result.json
    python scenario_runner.py --package-parent <dir> --mode timing --seed 923062 \
        --size 2400 --out timing.json

``--package-parent`` is the directory that contains the ``concord`` package to
evaluate (the submission root, or ``verifier/baseline`` for the oracle).

The runner executes hidden scenarios through the public ``concord`` API, then
computes independent consistency checks from the emitted trace:

* election safety: at most one leader per term;
* apply replay: apply indexes are contiguous, results match an independent
  state-machine re-implementation, snapshot digests and final KV match;
* read values: every ``ok`` read returns the value of the replayed state and
  its ``read_index`` has already been applied;
* trace accounting: sent = dropped + delivered + in-flight; dropped == due null.

Nodes that installed a snapshot cannot be replayed from index 1, so the replay
checks for those nodes start after the install event and their pre-install
history is skipped.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

VERIFIER_DIR = Path(__file__).resolve().parent

# The replication profile below mirrors bench/workload.py's ``replication``
# scenario semantics with hidden seed / hidden size.
REPLICATION_CONFIG: dict[str, Any] = {
    "node_ids": ["n1", "n2", "n3", "n4", "n5"],
    "seed": 1,
    "election_timeout": [15, 30],
    "heartbeat_interval": 10,
    "max_entries_per_append": 64,
    "snapshot_interval": 10000,
    "latency": 2,
    "read_timeout": 60,
}


def _command(index: int) -> str:
    """Return the deterministic command used by the replication workload."""
    if index % 11 == 10:
        return f"DEL key{index % 17}"
    if index % 5 == 4:
        return f"ADD counter {index % 7 + 1}"
    return f"SET key{index % 17} v{index % 97}"


def build_replication(seed: int, size: int) -> dict[str, Any]:
    """Build the replication scenario (same semantics as bench/workload.py)."""
    config = dict(REPLICATION_CONFIG)
    config["seed"] = seed
    ticks = 2 * size + 100
    ops: list[list[Any]] = []
    for index in range(size):
        ops.append([30 + 2 * index, "propose_leader", _command(index)])
    for tick in range(50, ticks, 60):
        ops.append([tick, "read_leader", f"key{(tick // 60) % 17}"])
    ops.sort(key=lambda op: op[0])
    return {"name": f"replication-{seed}-{size}", "config": config, "ticks": ticks, "ops": ops}


def make_config(cfg: dict[str, Any]) -> Any:
    """Convert a scenario config dict into ``concord.ClusterConfig``."""
    from concord import ClusterConfig

    values = dict(cfg)
    values["node_ids"] = tuple(values["node_ids"])
    values["election_timeout"] = tuple(values["election_timeout"])
    return ClusterConfig(**values)


def _apply_ref(kv: dict[str, Any], command: str) -> Any:
    """Independent re-implementation of the CONCORD state machine."""
    if command == "NOP":
        return None
    parts = command.split(" ")
    if parts[0] == "SET":
        previous = kv.get(parts[1])
        kv[parts[1]] = parts[2]
        return previous
    if parts[0] == "ADD":
        previous = kv.get(parts[1], 0)
        if not isinstance(previous, int):
            previous = 0
        value = previous + int(parts[2])
        kv[parts[1]] = value
        return value
    if parts[0] == "DEL":
        return kv.pop(parts[1], None)
    raise ValueError(f"bad command {command!r}")


def run_scenario(scenario: dict[str, Any], order_check: bool = True) -> Any:
    """Execute ``scenario`` through the public API and return the cluster."""
    from concord import Cluster

    config = make_config(scenario["config"])
    cluster = Cluster(config)
    by_tick: dict[int, list[list[Any]]] = {}
    for op in scenario["ops"]:
        by_tick.setdefault(int(op[0]), []).append(op)
    heal_at: int | None = None
    for tick in range(1, int(scenario["ticks"]) + 1):
        cluster.tick()
        if heal_at is not None and tick >= heal_at:
            cluster.heal()
            heal_at = None
        for op in by_tick.get(tick, ()):
            kind = op[1]
            if kind == "propose_leader":
                leader = cluster.leader()
                if leader is not None:
                    cluster.propose(leader, op[2])
            elif kind == "propose":
                cluster.propose(op[2], op[3])
            elif kind == "read_leader":
                leader = cluster.leader()
                if leader is not None:
                    cluster.request_read(leader, op[2])
            elif kind == "read":
                cluster.request_read(op[2], op[3])
            elif kind == "partition":
                cluster.partition(op[2])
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
                    heal_at = tick + int(op[2])
            elif kind == "partition_follower_alone":
                followers = [
                    node for node in config.node_ids if cluster.state(node)["role"] != "leader"
                ]
                if len(followers) == len(config.node_ids) - 1 and followers:
                    lagging = followers[0]
                    rest = [node for node in config.node_ids if node != lagging]
                    cluster.partition([[lagging], rest])
                    heal_at = tick + int(op[2])
            else:
                raise ValueError(f"unknown op kind {kind!r}")
    return cluster


def compute_checks(cluster: Any, summary: dict[str, Any]) -> dict[str, Any]:
    """Compute independent trace-based consistency checks."""
    lines = cluster.trace_lines()
    problems: dict[str, list[str]] = {
        "election_safety": [],
        "apply_replay": [],
        "read_values": [],
        "trace_accounting": [],
        "final_states": [],
    }
    leaders: dict[int, set[str]] = {}
    replay: dict[str, dict[str, Any] | None] = {}
    expected_next: dict[str, int] = {}
    installed: set[str] = set()
    event_counts: dict[str, int] = {}
    coverage = {
        "installs": 0,
        "snapshots": 0,
        "reads_ok": 0,
        "reads_not_leader": 0,
        "reads_not_ready": 0,
        "reads_timeout": 0,
        "partitions": 0,
        "heals": 0,
        "leaders": set(),
        "max_applied": 0,
    }
    dropped = 0
    sent = 0
    in_flight = 0
    for line in lines:
        item = json.loads(line)
        event = item["ev"]
        event_counts[event] = event_counts.get(event, 0) + 1
        if event == "role":
            if item["role"] == "leader":
                leaders.setdefault(item["term"], set()).add(item["node"])
                coverage["leaders"].add(item["node"])
        elif event == "apply":
            node = item["node"]
            index = item["index"]
            command = item["command"]
            expected = expected_next.get(node, 1)
            if index != expected:
                problems["apply_replay"].append(
                    f"{node}: apply index {index} after {expected - 1}"
                )
            expected_next[node] = index + 1
            if node not in installed:
                kv = replay.get(node)
                if kv is None:
                    kv = {}
                    replay[node] = kv
                if command == "NOP":
                    if item["result"] is not None:
                        problems["apply_replay"].append(f"{node}: NOP result {item['result']!r}")
                else:
                    try:
                        expected_result = _apply_ref(kv, command)
                    except Exception as exc:  # pragma: no cover - defensive
                        problems["apply_replay"].append(f"{node}: bad command {command!r}: {exc}")
                    else:
                        if expected_result != item["result"]:
                            problems["apply_replay"].append(
                                f"{node}: {command!r} result {item['result']!r} != {expected_result!r}"
                            )
            coverage["max_applied"] = max(coverage["max_applied"], index)
        elif event == "install":
            node = item["node"]
            installed.add(node)
            expected_next[node] = item["last_index"] + 1
            replay[node] = None
            coverage["installs"] += 1
        elif event == "snapshot":
            coverage["snapshots"] += 1
            node = item["node"]
            if node not in installed and node in replay and replay[node] is not None:
                from concord import state_digest

                if state_digest(replay[node]) != item["state_digest"]:
                    problems["apply_replay"].append(f"{node}: snapshot digest mismatch")
        elif event == "read":
            status = item["status"]
            key = "reads_" + status
            coverage[key] = coverage.get(key, 0) + 1
            if status == "ok":
                node = item["node"]
                if node not in installed and node in replay and replay[node] is not None:
                    expected_value = replay[node].get(item["key"])
                    if item["value"] != expected_value:
                        problems["read_values"].append(
                            f"{node}: read {item['key']!r} -> {item['value']!r} != {expected_value!r}"
                        )
                    applied = expected_next.get(node, 1) - 1
                    if item["read_index"] > applied:
                        problems["read_values"].append(
                            f"{node}: read_index {item['read_index']} > applied {applied}"
                        )
        elif event == "send":
            sent += 1
            if item["due"] is None:
                dropped += 1
            elif item["due"] > int(summary["ticks"]):
                in_flight += 1
        elif event == "partition":
            coverage["partitions"] += 1
        elif event == "heal":
            coverage["heals"] += 1
    for term, nodes in leaders.items():
        if len(nodes) > 1:
            problems["election_safety"].append(f"term {term}: leaders {sorted(nodes)}")
    if summary["messages_sent"] != sent:
        problems["trace_accounting"].append(f"sent {summary['messages_sent']} != trace {sent}")
    if summary["messages_dropped"] != dropped:
        problems["trace_accounting"].append(f"dropped {summary['messages_dropped']} != trace {dropped}")
    if summary["messages_delivered"] != sent - dropped - in_flight:
        problems["trace_accounting"].append(
            f"delivered {summary['messages_delivered']} != {sent - dropped - in_flight}"
        )
    for node_id, state in summary["final_states"].items():
        if state["last_applied"] != state["commit_index"]:
            problems["final_states"].append(f"{node_id}: applied != commit")
        if node_id not in installed:
            expected_applied = expected_next.get(node_id, 1) - 1
            if expected_applied != state["last_applied"]:
                problems["final_states"].append(
                    f"{node_id}: applied {state['last_applied']} != trace {expected_applied}"
                )
            if node_id in replay and replay[node_id] is not None:
                if replay[node_id] != state["kv"]:
                    problems["final_states"].append(f"{node_id}: kv mismatch with replay")
    coverage["leaders"] = sorted(coverage["leaders"])
    coverage["event_counts"] = event_counts
    return {
        "ok": not any(problems.values()),
        "problems": problems,
        "coverage": coverage,
    }


def main() -> int:
    """Run one mode and write the JSON result to ``--out``."""
    # Bind the timer before any submission module is imported so that the
    # candidate package cannot influence the measurement through ``time``.
    perf_counter = time.perf_counter
    parser = argparse.ArgumentParser(description="CONCORD hidden scenario runner")
    parser.add_argument("--package-parent", required=True)
    parser.add_argument("--mode", required=True, choices=["cases", "timing"])
    parser.add_argument("--case-set", default="all", choices=["all", "handwritten", "random"])
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--size", type=int, default=0)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    parent = str(Path(args.package_parent).resolve())
    sys.path.insert(0, parent)
    if str(VERIFIER_DIR) not in sys.path:
        sys.path.insert(1, str(VERIFIER_DIR))

    import hidden_cases  # noqa: E402
    import hidden_spec  # noqa: E402

    payload: dict[str, Any] = {"mode": args.mode, "package_parent": parent}
    if args.mode == "timing":
        scenario = build_replication(args.seed or hidden_spec.TIMING_SEED, args.size or hidden_spec.TIMING_SIZE)
        start = perf_counter()
        cluster = run_scenario(scenario)
        summary = cluster.summary()
        elapsed = perf_counter() - start
        payload["elapsed"] = elapsed
        payload["summary"] = summary
    else:
        cases = hidden_cases.all_cases()
        if args.case_set == "handwritten":
            cases = [case for case in cases if case["name"].startswith("h")]
        elif args.case_set == "random":
            cases = [case for case in cases if case["name"].startswith("r")]
        results: dict[str, Any] = {}
        for case in cases:
            try:
                cluster = run_scenario(case)
                summary = cluster.summary()
                checks = compute_checks(cluster, summary)
                results[case["name"]] = {"summary": summary, "checks": checks, "error": None}
            except Exception as exc:  # pragma: no cover - reported to verifier
                results[case["name"]] = {
                    "summary": None,
                    "checks": None,
                    "error": f"{type(exc).__name__}: {exc}",
                }
        payload["results"] = results
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
