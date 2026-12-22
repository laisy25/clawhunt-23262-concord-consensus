"""Linearizable ReadIndex barrier for CONCORD.

A leader serves a read only after (a) it has committed an entry in its current
term (its election no-op), and (b) a majority of nodes confirmed its
leadership for the read's term via ``ConfirmLeader``.  Pending reads resolve
once the barrier is confirmed and the applied index covers the read index;
otherwise they time out after ``read_timeout`` ticks.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from concord import messages
from concord.model import ClusterConfig

Emit = Callable[[dict[str, Any]], None]
Send = Callable[[str, str, dict[str, Any]], int]
AllocSeq = Callable[[], int]
Record = Callable[[int, dict[str, Any]], None]


class ReadBarrier:
    """Track pending linearizable reads for one leader replica."""

    def __init__(
        self,
        node_id: str,
        peers: tuple[str, ...],
        config: ClusterConfig,
        emit: Emit,
        send: Send,
        alloc_seq: AllocSeq,
        record: Record,
    ) -> None:
        """Bind the barrier to its owning node and transport callbacks."""
        self._node_id = node_id
        self._peers = peers
        self._config = config
        self._emit = emit
        self._send = send
        self._alloc_seq = alloc_seq
        self._record = record
        self.pending: list[dict[str, Any]] = []

    def _publish(self, result: dict[str, Any]) -> None:
        """Emit a terminal read event and store the result."""
        self._emit(result)
        self._record(int(result["seq"]), result)

    def request(
        self,
        tick: int,
        key: str,
        *,
        term: int,
        is_leader: bool,
        leader_id: str | None,
        commit_index: int,
        noop_index: int,
    ) -> int:
        """Start a read request and return its cluster-wide sequence number."""
        seq = self._alloc_seq()
        if not is_leader:
            self._publish(
                {
                    "seq": seq,
                    "node": self._node_id,
                    "key": key,
                    "status": "not_leader",
                    "tick": tick,
                    "leader": leader_id,
                }
            )
            return seq
        if commit_index < noop_index:
            self._publish(
                {
                    "seq": seq,
                    "node": self._node_id,
                    "key": key,
                    "status": "not_ready",
                    "tick": tick,
                    "leader": self._node_id,
                }
            )
            return seq
        pending = {
            "seq": seq,
            "key": key,
            "read_index": commit_index,
            "request_tick": tick,
            "confirmations": {self._node_id},
            "confirmed": False,
        }
        self.pending.append(pending)
        for peer in self._peers:
            self._send(
                self._node_id, peer, messages.confirm_leader(term, self._node_id, seq)
            )
        return seq

    def on_confirm_reply(
        self,
        tick: int,
        peer: str,
        read_seq: int,
        quorum: int,
        kv: dict[str, Any],
        applied: int,
    ) -> None:
        """Record one peer's confirmation for ``read_seq`` and resolve when ready."""
        for pending in self.pending:
            if pending["seq"] != read_seq:
                continue
            pending["confirmations"].add(peer)
            if len(pending["confirmations"]) >= quorum:
                pending["confirmed"] = True
            break
        self.resolve(tick, kv, applied)

    def resolve(
        self, tick: int, kv: dict[str, Any] | None, applied: int | None
    ) -> None:
        """Resolve every confirmed read whose read index has been applied."""
        if kv is None or applied is None:
            return
        ready: list[dict[str, Any]] = []
        remaining: list[dict[str, Any]] = []
        for pending in self.pending:
            if pending["confirmed"] and applied >= pending["read_index"]:
                ready.append(pending)
            else:
                remaining.append(pending)
        self.pending = remaining
        for pending in ready:
            self._publish(
                {
                    "seq": pending["seq"],
                    "node": self._node_id,
                    "key": pending["key"],
                    "status": "ok",
                    "tick": tick,
                    "leader": self._node_id,
                    "value": kv.get(pending["key"]),
                    "read_index": pending["read_index"],
                }
            )

    def check_timeouts(self, tick: int) -> None:
        """Resolve pending reads that waited at least ``read_timeout`` ticks."""
        remaining: list[dict[str, Any]] = []
        expired: list[dict[str, Any]] = []
        for pending in self.pending:
            if tick - pending["request_tick"] >= self._config.read_timeout:
                expired.append(pending)
            else:
                remaining.append(pending)
        self.pending = remaining
        for pending in expired:
            self._publish(
                {
                    "seq": pending["seq"],
                    "node": self._node_id,
                    "key": pending["key"],
                    "status": "timeout",
                    "tick": tick,
                    "leader": self._node_id,
                    "read_index": pending["read_index"],
                }
            )

    def fail_all(self, tick: int, leader_id: str | None) -> None:
        """Resolve every pending read with ``not_leader`` after a step-down."""
        pending = self.pending
        self.pending = []
        for item in pending:
            self._publish(
                {
                    "seq": item["seq"],
                    "node": self._node_id,
                    "key": item["key"],
                    "status": "not_leader",
                    "tick": tick,
                    "leader": leader_id,
                }
            )

    def summary(self) -> list[dict[str, Any]]:
        """Return pending reads as JSON-serialisable summary rows."""
        return [
            {
                "seq": item["seq"],
                "node": self._node_id,
                "key": item["key"],
                "read_index": item["read_index"],
                "request_tick": item["request_tick"],
                "confirmed": item["confirmed"],
            }
            for item in self.pending
        ]
