"""Hidden correctness scenarios for the CONCORD acceptance run.

Every scenario is a configuration plus a tick-indexed operation list.  The
scenario runner executes operations through the public ``concord`` API and
compares the resulting ``summary()`` with the oracle (unmodified starter).
Hand-written cases target specific protocol boundaries; random cases vary
cluster size, latency, timeouts, batch size, snapshot interval and partition
patterns deterministically from a hidden seed.
"""

from __future__ import annotations

import random
from typing import Any

NODES5 = ["n1", "n2", "n3", "n4", "n5"]
NODES3 = ["n1", "n2", "n3"]
NODES7 = ["n1", "n2", "n3", "n4", "n5", "n6", "n7"]


def _cfg(seed: int, **overrides: Any) -> dict[str, Any]:
    """Return a configuration dict with defaults overridden."""
    base: dict[str, Any] = {
        "node_ids": NODES5,
        "seed": seed,
        "election_timeout": [15, 30],
        "heartbeat_interval": 10,
        "max_entries_per_append": 64,
        "snapshot_interval": 0,
        "latency": 2,
        "read_timeout": 40,
    }
    base.update(overrides)
    return base


def _proposals(start: int, step: int, commands: list[str]) -> list[list[Any]]:
    """Return ``propose_leader`` operations at ``start + step * i``."""
    return [[start + step * index, "propose_leader", command] for index, command in enumerate(commands)]


HANDWRITTEN: list[dict[str, Any]] = [
    {
        "name": "h01_basic_replication",
        "config": _cfg(501, snapshot_interval=0),
        "ticks": 130,
        "ops": _proposals(
            40,
            4,
            ["SET alpha 1", "ADD counter 2", "ADD counter 3", "SET beta x", "DEL alpha"],
        )
        + [
            [70, "read_leader", "counter"],
            [90, "read_leader", "beta"],
            [100, "read", "n1", "counter"],
            [100, "read", "n2", "counter"],
            [100, "read", "n3", "counter"],
            [100, "read", "n4", "counter"],
            [100, "read", "n5", "counter"],
        ],
    },
    {
        "name": "h02_three_nodes_and_reads",
        "config": _cfg(
            502,
            node_ids=NODES3,
            election_timeout=[10, 18],
            heartbeat_interval=6,
            max_entries_per_append=2,
            snapshot_interval=0,
            latency=1,
            read_timeout=25,
        ),
        "ticks": 170,
        "ops": _proposals(30, 2, [f"ADD counter 1" for _ in range(16)])
        + [
            [70, "read_leader", "counter"],
            [75, "partition_leader", 35],
            [78, "propose_leader", "SET mid yes"],
            [80, "read_leader", "counter"],
            [82, "propose_leader", "ADD counter 5"],
            [120, "read_leader", "counter"],
            [135, "read", "n1", "counter"],
            [135, "read", "n2", "counter"],
            [135, "read", "n3", "counter"],
        ],
    },
    {
        "name": "h03_quorum_window",
        "config": _cfg(
            503,
            election_timeout=[18, 30],
            heartbeat_interval=10,
            snapshot_interval=0,
            latency=2,
            read_timeout=20,
        ),
        "ticks": 90,
        "ops": [
            [61, "partition_leader_plus_one", 12],
            [62, "propose_leader", "SET lonely yes"],
            [63, "read_leader", "lonely"],
        ],
    },
    {
        "name": "h04_election_restriction",
        "config": _cfg(
            504,
            election_timeout=[12, 24],
            heartbeat_interval=8,
            snapshot_interval=0,
            latency=1,
            read_timeout=30,
        ),
        "ticks": 320,
        "ops": [
            [52, "partition_follower_alone", 110],
            [58, "propose_leader", "SET sentinel one"],
            [60, "propose_leader", "SET sentinel two"],
            [62, "propose_leader", "ADD counter 2"],
            [64, "propose_leader", "ADD counter 3"],
            [70, "read_leader", "sentinel"],
            [55, "read_leader", "sentinel"],
            [200, "read_leader", "sentinel"],
            [210, "read", "n1", "counter"],
        ],
    },
    {
        "name": "h05_conflict_truncation_install",
        "config": _cfg(
            505,
            election_timeout=[18, 30],
            heartbeat_interval=8,
            max_entries_per_append=4,
            snapshot_interval=6,
            latency=1,
            read_timeout=30,
        ),
        "ticks": 360,
        "ops": [
            [51, "partition_leader", 150],
            [53, "propose_leader", "SET ghost0 yes"],
            [56, "propose_leader", "SET ghost1 yes"],
            [59, "propose_leader", "SET ghost2 yes"],
            [62, "propose_leader", "SET ghost3 yes"],
            [90, "propose_leader", "SET real0 yes"],
            [93, "propose_leader", "SET real1 yes"],
            [96, "propose_leader", "SET real2 yes"],
            [99, "propose_leader", "ADD counter 2"],
            [102, "propose_leader", "ADD counter 2"],
            [105, "propose_leader", "ADD counter 2"],
            [108, "propose_leader", "SET real3 yes"],
            [111, "propose_leader", "SET real4 yes"],
            [220, "read_leader", "counter"],
            [230, "read", "n1", "real4"],
            [230, "read", "n2", "real4"],
            [230, "read", "n3", "real4"],
            [230, "read", "n4", "real4"],
            [230, "read", "n5", "real4"],
        ],
    },
    {
        "name": "h06_snapshot_lagging_follower",
        "config": _cfg(
            506,
            election_timeout=[8, 16],
            heartbeat_interval=6,
            max_entries_per_append=8,
            snapshot_interval=4,
            latency=1,
            read_timeout=30,
        ),
        "ticks": 270,
        "ops": [[31, "partition_follower_alone", 130]]
        + _proposals(40, 2, [f"ADD counter {index % 3 + 1}" for index in range(25)])
        + [
            [60, "read_leader", "counter"],
            [200, "read_leader", "counter"],
            [215, "read", "n1", "counter"],
            [215, "read", "n2", "counter"],
            [215, "read", "n3", "counter"],
            [215, "read", "n4", "counter"],
            [215, "read", "n5", "counter"],
        ],
    },
    {
        "name": "h07_read_barrier_timeout",
        "config": _cfg(
            507,
            election_timeout=[12, 24],
            heartbeat_interval=8,
            snapshot_interval=0,
            latency=1,
            read_timeout=10,
        ),
        "ticks": 130,
        "ops": [
            [58, "propose_leader", "SET a 1"],
            [61, "partition_leader_plus_one", 12],
            [62, "read_leader", "a"],
            [85, "read_leader", "a"],
            [100, "read", "n1", "a"],
        ],
    },
    {
        "name": "h08_read_not_ready_early",
        "config": _cfg(
            508,
            node_ids=NODES3,
            election_timeout=[8, 18],
            heartbeat_interval=5,
            snapshot_interval=0,
            latency=2,
            read_timeout=20,
        ),
        "ticks": 95,
        "ops": [
            [4, "read", "n1", "x"],
            [5, "read", "n2", "x"],
            [6, "read", "n3", "x"],
            [30, "propose_leader", "SET x 7"],
        ]
        + [[tick, "read_leader", "x"] for tick in range(6, 48)],
    },
    {
        "name": "h09_batch_catch_up",
        "config": _cfg(
            509,
            election_timeout=[10, 20],
            heartbeat_interval=7,
            max_entries_per_append=2,
            snapshot_interval=0,
            latency=1,
            read_timeout=30,
        ),
        "ticks": 250,
        "ops": [[31, "partition_follower_alone", 90]]
        + _proposals(40, 2, [f"SET k{index % 5} v{index}" for index in range(20)])
        + [
            [160, "read_leader", "k1"],
            [175, "read", "n1", "k1"],
            [175, "read", "n2", "k1"],
            [175, "read", "n3", "k1"],
            [175, "read", "n4", "k1"],
            [175, "read", "n5", "k1"],
        ],
    },
    {
        "name": "h10_command_semantics",
        "config": _cfg(
            510,
            node_ids=NODES3,
            election_timeout=[8, 16],
            heartbeat_interval=5,
            snapshot_interval=0,
            latency=1,
            read_timeout=20,
        ),
        "ticks": 140,
        "ops": _proposals(
            30,
            2,
            [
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
                "SET z 9",
                "ADD z -4",
                "DEL z",
                "SET a 2",
                "ADD a 1",
            ],
        )
        + [
            [70, "read_leader", "b"],
            [75, "read_leader", "a"],
            [80, "read", "n1", "b"],
        ],
    },
    {
        "name": "h11_seven_nodes_failover",
        "config": _cfg(
            511,
            node_ids=NODES7,
            election_timeout=[14, 28],
            heartbeat_interval=9,
            max_entries_per_append=16,
            snapshot_interval=12,
            latency=2,
            read_timeout=40,
        ),
        "ticks": 330,
        "ops": _proposals(40, 2, [f"ADD counter {index % 4 + 1}" for index in range(24)])
        + [
            [90, "partition_leader", 50],
            [93, "propose_leader", "SET ghost yes"],
            [96, "propose_leader", "ADD counter 1"],
            [100, "read_leader", "counter"],
            [160, "read_leader", "counter"],
            [180, "read", "n1", "counter"],
            [180, "read", "n2", "counter"],
            [180, "read", "n3", "counter"],
            [180, "read", "n4", "counter"],
            [180, "read", "n5", "counter"],
            [180, "read", "n6", "counter"],
            [180, "read", "n7", "counter"],
        ],
    },
    {
        "name": "h12_partition_churn",
        "config": _cfg(
            512,
            election_timeout=[10, 22],
            heartbeat_interval=6,
            max_entries_per_append=5,
            snapshot_interval=7,
            latency=1,
            read_timeout=18,
        ),
        "ticks": 330,
        "ops": _proposals(30, 2, [f"SET k{index % 6} v{index}" for index in range(40)])
        + [
            [70, "partition_leader", 24],
            [72, "propose_leader", "SET churn1 yes"],
            [74, "read_leader", "churn1"],
            [110, "partition_follower_alone", 40],
            [112, "propose_leader", "SET churn2 yes"],
            [115, "read_leader", "churn2"],
            [165, "partition_leader_plus_one", 30],
            [168, "propose_leader", "SET churn3 yes"],
            [170, "read_leader", "churn3"],
            [215, "read_leader", "k1"],
            [230, "read", "n1", "k1"],
            [230, "read", "n2", "k1"],
            [230, "read", "n3", "k1"],
            [230, "read", "n4", "k1"],
            [230, "read", "n5", "k1"],
        ],
    },
]


def _random_command(rng: random.Random) -> str:
    """Return a deterministic random valid command."""
    kind = rng.randrange(6)
    if kind == 0:
        return f"DEL k{rng.randrange(9)}"
    if kind in (1, 2):
        return f"ADD counter {rng.randrange(-3, 7)}"
    return f"SET k{rng.randrange(9)} v{rng.randrange(60)}"


def build_random(seed: int) -> dict[str, Any]:
    """Build one deterministic random scenario from ``seed``."""
    rng = random.Random(seed)
    if seed % 7 == 0:
        node_ids = list(NODES7)
    elif seed % 2 == 0:
        node_ids = list(NODES3)
    else:
        node_ids = list(NODES5)
    latency = 1 if rng.random() < 0.6 else 2
    low = rng.choice([8, 9, 10, 12, 14])
    high = low + rng.choice([6, 8, 10, 14])
    heartbeat = rng.choice([5, 6, 7, 8, 10])
    config = _cfg(
        seed,
        node_ids=node_ids,
        election_timeout=[low, high],
        heartbeat_interval=heartbeat,
        max_entries_per_append=rng.choice([1, 2, 3, 5, 8]),
        snapshot_interval=rng.choice([0, 4, 6, 9, 12]),
        latency=latency,
        read_timeout=rng.choice([15, 20, 25, 35]),
    )
    size = rng.randint(30, 55)
    ticks = 2 * size + 270
    ops: list[list[Any]] = []
    for index in range(size):
        ops.append([28 + 2 * index, "propose_leader", _random_command(rng)])
    read_step = rng.choice([7, 9, 11])
    for tick in range(36, ticks, read_step):
        ops.append([tick, "read_leader", f"k{rng.randrange(9)}"])
    period = rng.choice([110, 130, 150])
    kinds = ["partition_leader", "partition_follower_alone", "partition_leader_plus_one"]
    first = 70 + rng.randrange(0, 16)
    index = 0
    for tick in range(first, ticks - 70, period):
        kind = kinds[(index + seed) % 3]
        ops.append([tick, kind, rng.choice([24, 32, 40, 50])])
        ops.append([tick + 2, "propose_leader", _random_command(rng)])
        ops.append([tick + 4, "read_leader", f"k{rng.randrange(9)}"])
        index += 1
    tail = ticks - 25
    for node_id in node_ids:
        ops.append([tail, "read", node_id, f"k{rng.randrange(9)}"])
    ops.sort(key=lambda op: op[0])
    return {"name": f"r{seed}", "config": config, "ticks": ticks, "ops": ops}


RANDOM_SEEDS = (930001, 930002, 930003, 930004, 930005, 930006)


def all_cases() -> list[dict[str, Any]]:
    """Return every hidden correctness scenario (hand-written + random)."""
    cases = list(HANDWRITTEN)
    cases.extend(build_random(seed) for seed in RANDOM_SEEDS)
    return cases
