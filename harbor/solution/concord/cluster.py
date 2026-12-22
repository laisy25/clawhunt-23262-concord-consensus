"""Deterministic in-process cluster simulator for CONCORD.

The cluster owns the virtual clock, the fixed-latency network, partitions and
the canonical trace.  One call to :meth:`Cluster.tick` does, in order:

1. deliver every message whose due tick equals the new tick, in send order;
2. let every node (in configuration order) fire its timers;
3. return, so the caller can issue client operations for that tick.

Messages sent while delivering are scheduled at least one tick later, so a
single tick never cascades.  Partitions are checked when a message is sent: a
message across groups is recorded with ``"due": null`` and never delivered.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from concord.model import (
    ClusterConfig,
    NodeNotFoundError,
    PartitionError,
    validate_command,
)
from concord.replica import Replica
from concord.trace import Trace

Pending = tuple[int, int, str, str, dict[str, Any]]


class Cluster:
    """A deterministic CONCORD cluster: nodes, transport, clocks, partitions and trace."""

    def __init__(self, config: ClusterConfig) -> None:
        """Validate ``config`` and create all replicas at tick 0."""
        config.validate()
        self.config = config
        self.trace = Trace()
        self.tick_value = 0
        self.nodes: dict[str, Replica] = {}
        self._send_seq = 0
        self._read_seq = 0
        self._pending: list[Pending] = []
        self._delivered = 0
        self._dropped = 0
        self._client_results: list[dict[str, Any]] = []
        self._read_results: dict[int, dict[str, Any]] = {}
        self._groups: tuple[tuple[str, ...], ...] = (tuple(config.node_ids),)
        self._group_of = {node_id: 0 for node_id in config.node_ids}
        for node_id in config.node_ids:
            peers = tuple(peer for peer in config.node_ids if peer != node_id)
            self.nodes[node_id] = Replica(
                node_id,
                peers,
                config,
                self.trace,
                self._send,
                self._alloc_read_seq,
                self._record_read,
            )

    # ------------------------------------------------------------------
    # clock and transport
    # ------------------------------------------------------------------

    def tick(self) -> int:
        """Advance the virtual clock by one tick and return the new tick number."""
        self.tick_value += 1
        current = self.tick_value
        self._deliver_due(current)
        for node_id in self.config.node_ids:
            self.nodes[node_id].on_timer(current)
        return current

    def run(self, ticks: int) -> int:
        """Advance ``ticks`` ticks and return the current tick number."""
        for _ in range(ticks):
            self.tick()
        return self.tick_value

    def _deliver_due(self, tick: int) -> None:
        """Deliver all messages due at ``tick`` in ascending send sequence order."""
        due: list[Pending] = []
        remaining: list[Pending] = []
        for item in self._pending:
            if item[0] == tick:
                due.append(item)
            else:
                remaining.append(item)
        self._pending = remaining
        due.sort(key=lambda item: item[1])
        for _, _, src, dst, msg in due:
            self._delivered += 1
            self.nodes[dst].on_message(tick, src, msg)

    def _send(self, src: str, dst: str, msg: dict[str, Any]) -> int:
        """Record a send, drop it across a partition or schedule it for delivery."""
        self._send_seq += 1
        seq = self._send_seq
        reachable = self._group_of.get(src) == self._group_of.get(dst)
        due = self.tick_value + self.config.latency if reachable else None
        self.trace.emit(
            "send",
            tick=self.tick_value,
            seq=seq,
            src=src,
            dst=dst,
            due=due,
            msg=msg,
        )
        if due is None:
            self._dropped += 1
        else:
            self._pending.append((due, seq, src, dst, msg))
        return seq

    def _alloc_read_seq(self) -> int:
        """Allocate the next cluster-wide read sequence number."""
        self._read_seq += 1
        return self._read_seq

    def _record_read(self, seq: int, result: dict[str, Any]) -> None:
        """Store a terminal read result for :meth:`read_result` and the summary."""
        self._read_results[seq] = result

    # ------------------------------------------------------------------
    # membership, partitions and inspection
    # ------------------------------------------------------------------

    def _require_node(self, node_id: str) -> Replica:
        """Return the replica for ``node_id`` or raise :class:`NodeNotFoundError`."""
        node = self.nodes.get(node_id)
        if node is None:
            raise NodeNotFoundError(f"unknown node: {node_id!r}")
        return node

    def leader(self) -> str | None:
        """Return the highest-term leader (earliest in config order on ties)."""
        leaders = [node for node in self.nodes.values() if node.role == "leader"]
        if not leaders:
            return None
        order = self.config.node_ids.index
        leaders.sort(key=lambda node: (-node.current_term, order(node.node_id)))
        return leaders[0].node_id

    def state(self, node_id: str) -> dict[str, Any]:
        """Return a JSON-serialisable snapshot of one replica's observable state."""
        return self._require_node(node_id).state()

    def partition(self, groups: Iterable[Iterable[str]]) -> None:
        """Partition the network into disjoint groups covering every node once."""
        normalized: list[tuple[str, ...]] = []
        seen: set[str] = set()
        order = self.config.node_ids.index
        for group in groups:
            members = sorted(group, key=order)
            if not members:
                raise PartitionError("partition groups must not be empty")
            normalized.append(tuple(members))
            seen.update(members)
        if seen != set(self.config.node_ids) or sum(len(g) for g in normalized) != len(
            self.nodes
        ):
            raise PartitionError("partition groups must cover every node exactly once")
        normalized.sort(key=lambda group: order(group[0]))
        self._groups = tuple(normalized)
        self._group_of = {
            node_id: index
            for index, group in enumerate(normalized)
            for node_id in group
        }
        self.trace.emit(
            "partition",
            tick=self.tick_value,
            groups=[list(group) for group in normalized],
        )

    def heal(self) -> None:
        """Merge all partitions back into one fully connected group."""
        self._groups = (tuple(self.config.node_ids),)
        self._group_of = {node_id: 0 for node_id in self.config.node_ids}
        self.trace.emit("heal", tick=self.tick_value)

    def trace_lines(self) -> list[str]:
        """Return a copy of all canonical trace lines."""
        return self.trace.lines()

    def trace_digest(self) -> str:
        """Return the SHA-256 digest of the canonical trace."""
        return self.trace.digest()

    # ------------------------------------------------------------------
    # client operations
    # ------------------------------------------------------------------

    def propose(self, node_id: str, command: str) -> dict[str, Any]:
        """Submit ``command`` to ``node_id`` and return the client result."""
        node = self._require_node(node_id)
        validate_command(command)
        result = node.propose(self.tick_value, command)
        self._client_results.append(result)
        return result

    def request_read(self, node_id: str, key: str) -> int:
        """Request a linearizable read of ``key`` at ``node_id``; return the read seq."""
        node = self._require_node(node_id)
        if not isinstance(key, str):
            raise TypeError("key must be a str")
        return node.request_read(self.tick_value, key)

    def read_result(self, seq: int) -> dict[str, Any] | None:
        """Return the terminal result of read ``seq``, or ``None`` while pending."""
        result = self._read_results.get(seq)
        return dict(result) if result is not None else None

    # ------------------------------------------------------------------
    # summary
    # ------------------------------------------------------------------

    def summary(self) -> dict[str, Any]:
        """Return the canonical, JSON-serialisable outcome of the whole scenario."""
        read_results = [self._read_results[seq] for seq in sorted(self._read_results)]
        pending_reads: list[dict[str, Any]] = []
        for node_id in self.config.node_ids:
            pending_reads.extend(self.nodes[node_id].pending_reads())
        pending_reads.sort(key=lambda item: item["seq"])
        return {
            "config": self.config.to_dict(),
            "ticks": self.tick_value,
            "trace_digest": self.trace.digest(),
            "trace_events": len(self.trace),
            "messages_sent": self._send_seq,
            "messages_delivered": self._delivered,
            "messages_dropped": self._dropped,
            "client_results": list(self._client_results),
            "read_results": read_results,
            "pending_reads": pending_reads,
            "final_states": {
                node_id: self.nodes[node_id].state() for node_id in self.config.node_ids
            },
        }
