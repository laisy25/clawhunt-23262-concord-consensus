"""Raft-style consensus replica for CONCORD.

The replica processes one deterministic event at a time.  It never reads the
clock, the environment, files or randomness: election timeouts are derived
from ``(seed, node_id, term)`` and every outbound message goes through the
cluster transport callback.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from concord import messages
from concord.log import ReplicatedLog
from concord.model import (
    NOP_COMMAND,
    ClusterConfig,
    Entry,
    apply_command,
    stable_hash,
    state_digest,
)
from concord.readbarrier import ReadBarrier
from concord.trace import Trace

Send = Callable[[str, str, dict[str, Any]], int]
AllocSeq = Callable[[], int]
RecordRead = Callable[[int, dict[str, Any]], None]


class Replica:
    """One CONCORD node: election, replication, commit, snapshots and reads."""

    def __init__(
        self,
        node_id: str,
        peers: tuple[str, ...],
        config: ClusterConfig,
        trace: Trace,
        send: Send,
        alloc_read_seq: AllocSeq,
        record_read: RecordRead,
    ) -> None:
        """Create a follower at term 0 with an empty log, state and read barrier."""
        self.node_id = node_id
        self.peers = peers
        self.config = config
        self._trace = trace
        self._send = send
        self.current_term = 0
        self.voted_for: str | None = None
        self.role = "follower"
        self.leader_id: str | None = None
        self.commit_index = 0
        self.last_applied = 0
        self.votes: set[str] = set()
        self.next_index: dict[str, int] = {}
        self.match_index: dict[str, int] = {}
        self.noop_index = 0
        self.heartbeat_deadline = 0
        self.election_deadline = self._timeout()
        self.snapshot_last_index = 0
        self.snapshot_last_term = 0
        self.snapshot_state: dict[str, Any] = {}
        self.kv: dict[str, Any] = {}
        self._log = ReplicatedLog()
        self._role_key: tuple[str, int, str | None] = ("follower", 0, None)
        self._read_barrier = ReadBarrier(
            node_id, peers, config, self._emit_read, send, alloc_read_seq, record_read
        )
        self._handlers: dict[str, Callable[[int, str, dict[str, Any]], None]] = {
            messages.REQUEST_VOTE: self._on_request_vote,
            messages.REQUEST_VOTE_REPLY: self._on_request_vote_reply,
            messages.APPEND_ENTRIES: self._on_append_entries,
            messages.APPEND_ENTRIES_REPLY: self._on_append_entries_reply,
            messages.CONFIRM_LEADER: self._on_confirm_leader,
            messages.CONFIRM_LEADER_REPLY: self._on_confirm_leader_reply,
            messages.INSTALL_SNAPSHOT: self._on_install_snapshot,
            messages.INSTALL_SNAPSHOT_REPLY: self._on_install_snapshot_reply,
        }

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        """Return a JSON-serialisable snapshot of this replica's observable state."""
        return {
            "node": self.node_id,
            "role": self.role,
            "term": self.current_term,
            "leader": self.leader_id,
            "voted_for": self.voted_for,
            "commit_index": self.commit_index,
            "last_applied": self.last_applied,
            "last_log_index": self._log.last_index(),
            "last_log_term": self._log.last_term(),
            "snapshot_index": self.snapshot_last_index,
            "snapshot_term": self.snapshot_last_term,
            "kv": dict(self.kv),
        }

    def pending_reads(self) -> list[dict[str, Any]]:
        """Return pending reads as summary rows (empty unless this node is leader)."""
        return self._read_barrier.summary()

    def propose(self, tick: int, command: str) -> dict[str, Any]:
        """Append a client command (leader only) and return the client result."""
        if self.role != "leader":
            result: dict[str, Any] = {
                "tick": tick,
                "node": self.node_id,
                "command": command,
                "ok": False,
                "error": "not_leader",
                "leader": self.leader_id,
            }
            self._trace.emit("client", **result)
            return result
        index = self._log.last_index() + 1
        term = self.current_term
        self._log.append(Entry(index=index, term=term, command=command))
        result = {
            "tick": tick,
            "node": self.node_id,
            "command": command,
            "ok": True,
            "index": index,
            "term": term,
        }
        self._trace.emit("client", **result)
        self._replicate_all(tick)
        return result

    def request_read(self, tick: int, key: str) -> int:
        """Start a linearizable read; return its sequence number."""
        return self._read_barrier.request(
            tick,
            key,
            term=self.current_term,
            is_leader=self.role == "leader",
            leader_id=self.leader_id,
            commit_index=self.commit_index,
            noop_index=self.noop_index,
        )

    def on_timer(self, tick: int) -> None:
        """Advance timers by one tick: read timeouts, heartbeats or elections."""
        if self.role == "leader":
            self._read_barrier.check_timeouts(tick)
            if tick >= self.heartbeat_deadline:
                self.heartbeat_deadline = tick + self.config.heartbeat_interval
                self._replicate_all(tick)
        elif tick >= self.election_deadline:
            self._start_election(tick)

    def on_message(self, tick: int, src: str, msg: dict[str, Any]) -> None:
        """Dispatch one incoming RPC to its handler."""
        handler = self._handlers.get(msg.get("rpc"))
        if handler is not None:
            handler(tick, src, msg)

    # ------------------------------------------------------------------
    # state helpers
    # ------------------------------------------------------------------

    def _timeout(self) -> int:
        """Return this node's deterministic election timeout for the current term."""
        low, high = self.config.election_timeout
        span = high - low + 1
        return (
            low + stable_hash(self.config.seed, self.node_id, self.current_term) % span
        )

    def _quorum(self) -> int:
        """Return the majority size of the cluster (including this node)."""
        return (len(self.peers) + 1) // 2 + 1

    def _emit_role(self, tick: int) -> None:
        """Emit a ``role`` event when ``(role, term, leader)`` changed."""
        key = (self.role, self.current_term, self.leader_id)
        if key == self._role_key:
            return
        self._role_key = key
        self._trace.emit(
            "role",
            tick=tick,
            node=self.node_id,
            role=self.role,
            term=self.current_term,
            leader=self.leader_id,
        )

    def _emit_read(self, result: dict[str, Any]) -> None:
        """Emit one terminal ``read`` event."""
        self._trace.emit("read", **result)

    def _reply_append(
        self,
        tick: int,
        src: str,
        success: bool,
        match_index: int = 0,
        conflict_index: int = 0,
        conflict_term: int = 0,
    ) -> None:
        """Send an ``AppendEntriesReply`` to ``src``."""
        msg = messages.append_entries_reply(
            self.current_term, success, match_index, conflict_index, conflict_term
        )
        self._send(self.node_id, src, msg)

    def _step_down(self, tick: int, new_term: int, leader_id: str | None) -> None:
        """Become a follower at ``new_term`` and fail any pending reads."""
        was_leader = self.role == "leader"
        if new_term > self.current_term:
            self.current_term = new_term
            self.voted_for = None
        self.role = "follower"
        self.leader_id = leader_id
        self.heartbeat_deadline = 0
        self.election_deadline = tick + self._timeout()
        self.votes = set()
        self.next_index = {}
        self.match_index = {}
        self._emit_role(tick)
        if was_leader:
            self._read_barrier.fail_all(tick, leader_id)

    def _accept_leader_term(self, tick: int, msg: dict[str, Any]) -> bool:
        """Apply term/leader transition rules; return False for a stale message."""
        term = msg["term"]
        if term < self.current_term:
            return False
        if term > self.current_term:
            self._step_down(tick, term, msg["leader"])
            return True
        if self.role != "follower":
            self._step_down(tick, term, msg["leader"])
        elif self.leader_id != msg["leader"]:
            self.leader_id = msg["leader"]
            self._emit_role(tick)
        return True

    def _start_election(self, tick: int) -> None:
        """Increment the term, vote for self and request votes from every peer."""
        self.current_term += 1
        self.role = "candidate"
        self.voted_for = self.node_id
        self.leader_id = None
        self.votes = {self.node_id}
        self.heartbeat_deadline = 0
        self.election_deadline = tick + self._timeout()
        self._emit_role(tick)
        msg = messages.request_vote(
            self.current_term,
            self.node_id,
            self._log.last_index(),
            self._log.last_term(),
        )
        for peer in self.peers:
            self._send(self.node_id, peer, msg)

    def _become_leader(self, tick: int) -> None:
        """Become leader, append the term no-op and start replicating."""
        self.role = "leader"
        self.leader_id = self.node_id
        self.votes = set()
        last = self._log.last_index()
        self.next_index = {peer: last + 1 for peer in self.peers}
        self.match_index = {peer: 0 for peer in self.peers}
        self.noop_index = last + 1
        self.heartbeat_deadline = tick + self.config.heartbeat_interval
        self._emit_role(tick)
        self._log.append(
            Entry(index=self.noop_index, term=self.current_term, command=NOP_COMMAND)
        )
        self._replicate_all(tick)

    def _replicate_all(self, tick: int) -> None:
        """Send the next AppendEntries/InstallSnapshot to every peer in config order."""
        for peer in self.peers:
            self._send_append(tick, peer)

    # ------------------------------------------------------------------
    # leader replication and commit
    # ------------------------------------------------------------------

    def _send_append(self, tick: int, peer: str) -> None:
        """Send one AppendEntries batch, or an InstallSnapshot when it is needed."""
        next_index = self.next_index.get(peer, 1)
        snap_index = self.snapshot_last_index
        if next_index <= snap_index:
            state = dict(self.snapshot_state)
            msg = messages.install_snapshot(
                self.current_term,
                self.node_id,
                snap_index,
                self.snapshot_last_term,
                state,
                state_digest(state),
            )
            self._send(self.node_id, peer, msg)
            return
        prev_index = next_index - 1
        if prev_index == 0:
            prev_term = 0
        elif prev_index == snap_index:
            prev_term = self.snapshot_last_term
        else:
            prev_term = self._log.term_at(prev_index)
        last = self._log.last_index()
        end = min(last, next_index + self.config.max_entries_per_append - 1)
        entries: list[list[Any]] = []
        if next_index <= last:
            entries = [
                [entry.index, entry.term, entry.command]
                for entry in self._log.suffix(next_index, end)
            ]
        msg = messages.append_entries(
            self.current_term,
            self.node_id,
            prev_index,
            prev_term,
            entries,
            self.commit_index,
        )
        self._send(self.node_id, peer, msg)

    def _advance_commit(self, tick: int) -> None:
        """Advance the leader commit index from the quorum match index.

        The quorum index is the majority-th largest value among the peers'
        match indexes and the leader's own last index.  Terms in the log are
        non-decreasing and the current term starts at the leader's election
        no-op, so the only candidate is the quorum index itself: when it lies
        below the no-op it belongs to an older term and must not be committed
        directly.
        """
        majority = self._quorum()
        last = self._log.last_index()
        matches = [self.match_index.get(peer, 0) for peer in self.peers]
        matches.append(last)
        matches.sort(reverse=True)
        quorum_index = matches[majority - 1]
        if (
            quorum_index <= self.commit_index
            or quorum_index <= self.snapshot_last_index
        ):
            return
        if self._log.term_at(quorum_index) != self.current_term:
            return
        self.commit_index = quorum_index
        self._apply_committed(tick)

    def _handle_append_success(self, tick: int, peer: str, match: int) -> None:
        """Update the peer's match index and push further entries when needed."""
        advanced = False
        if match > self.match_index.get(peer, 0):
            self.match_index[peer] = match
            if match + 1 > self.next_index.get(peer, 1):
                self.next_index[peer] = match + 1
            advanced = True
            self._advance_commit(tick)
        if advanced and self.next_index.get(peer, 1) <= self._log.last_index():
            self._send_append(tick, peer)

    def _handle_append_reject(
        self, tick: int, peer: str, conflict_term: int, conflict_index: int
    ) -> None:
        """Back up ``next_index`` using conflict hints and retry immediately."""
        last = self._log.last_index()
        if conflict_term:
            last_of_term = self._log.last_index_of_term(conflict_term)
            next_index = (
                last_of_term + 1 if last_of_term is not None else conflict_index
            )
        else:
            next_index = conflict_index
        self.next_index[peer] = max(1, min(next_index, last + 1))
        self._send_append(tick, peer)

    def _on_append_entries_reply(
        self, tick: int, src: str, msg: dict[str, Any]
    ) -> None:
        """Handle a follower's AppendEntries response on the leader."""
        term = msg["term"]
        if term > self.current_term:
            self._step_down(tick, term, None)
            return
        if self.role != "leader" or term != self.current_term:
            return
        if msg["success"]:
            self._handle_append_success(tick, src, msg["match_index"])
        else:
            self._handle_append_reject(
                tick, src, msg["conflict_term"], msg["conflict_index"]
            )

    def _on_install_snapshot_reply(
        self, tick: int, src: str, msg: dict[str, Any]
    ) -> None:
        """Handle a follower's InstallSnapshot response on the leader."""
        term = msg["term"]
        if term > self.current_term:
            self._step_down(tick, term, None)
            return
        if self.role != "leader" or term != self.current_term:
            return
        if msg["success"]:
            self._handle_append_success(tick, src, msg["match_index"])

    # ------------------------------------------------------------------
    # follower append / install
    # ------------------------------------------------------------------

    def _on_append_entries(self, tick: int, src: str, msg: dict[str, Any]) -> None:
        """Handle an AppendEntries RPC on a follower, candidate or stale leader."""
        if msg["term"] < self.current_term:
            self._reply_append(tick, src, False)
            return
        self._accept_leader_term(tick, msg)
        self.election_deadline = tick + self._timeout()
        if not self._prev_matches(tick, src, msg):
            return
        if not self._entries_contiguous(msg["entries"], msg["prev_log_index"]):
            self._reply_append(
                tick, src, False, conflict_index=self._log.last_index() + 1
            )
            return
        match = self._store_entries(msg)
        self._advance_follower_commit(tick, msg["leader_commit"])
        self._reply_append(tick, src, True, match_index=match)

    def _prev_matches(self, tick: int, src: str, msg: dict[str, Any]) -> bool:
        """Check the ``prev_log_index``/``prev_log_term`` precondition."""
        prev_index = msg["prev_log_index"]
        prev_term = msg["prev_log_term"]
        snap_index = self.snapshot_last_index
        last = self._log.last_index()
        if prev_index > last:
            self._reply_append(tick, src, False, conflict_index=last + 1)
            return False
        if prev_index < snap_index:
            self._reply_append(tick, src, False, conflict_index=snap_index + 1)
            return False
        if prev_index == snap_index:
            actual_term = self.snapshot_last_term
        elif prev_index == 0:
            actual_term = 0
        else:
            actual_term = self._log.term_at(prev_index)
        if actual_term == prev_term:
            return True
        if prev_index == snap_index:
            conflict_index = snap_index + 1
            conflict_term = self.snapshot_last_term
        elif prev_index == 0:
            conflict_index = 1
            conflict_term = 0
        else:
            conflict_index = self._log.first_index_of_term(actual_term)
            conflict_term = actual_term
        self._reply_append(
            tick, src, False, conflict_index=conflict_index, conflict_term=conflict_term
        )
        return False

    def _entries_contiguous(self, entries: list[list[Any]], prev_index: int) -> bool:
        """Return True when entries are exactly ``prev_index + 1, +2, ...``."""
        for offset, raw in enumerate(entries):
            if raw[0] != prev_index + 1 + offset:
                return False
        return True

    def _store_entries(self, msg: dict[str, Any]) -> int:
        """Merge incoming entries into the log (truncating on conflict) and return match index."""
        for raw in msg["entries"]:
            index, term, command = raw[0], raw[1], raw[2]
            if index <= self.snapshot_last_index:
                continue
            if index <= self._log.last_index():
                if self._log.term_at(index) != term:
                    self._log.truncate_from(index)
                    self._log.append(Entry(index=index, term=term, command=command))
            else:
                self._log.append(Entry(index=index, term=term, command=command))
        return msg["prev_log_index"] + len(msg["entries"])

    def _advance_follower_commit(self, tick: int, leader_commit: int) -> None:
        """Advance the follower's commit index from ``leader_commit`` and apply."""
        new_commit = min(leader_commit, self._log.last_index())
        if new_commit > self.commit_index:
            self.commit_index = new_commit
            self._apply_committed(tick)

    def _on_install_snapshot(self, tick: int, src: str, msg: dict[str, Any]) -> None:
        """Handle an InstallSnapshot RPC and replace local state when it is newer."""
        if msg["term"] < self.current_term:
            reply = messages.install_snapshot_reply(self.current_term, False)
            self._send(self.node_id, src, reply)
            return
        self._accept_leader_term(tick, msg)
        self.election_deadline = tick + self._timeout()
        included = msg["last_included_index"]
        included_term = msg["last_included_term"]
        if included <= self.snapshot_last_index:
            match = self.snapshot_last_index
        elif included <= self.commit_index:
            match = self.commit_index
        else:
            match = self._install_snapshot(tick, msg, included, included_term)
        reply = messages.install_snapshot_reply(self.current_term, True, match)
        self._send(self.node_id, src, reply)

    def _install_snapshot(
        self, tick: int, msg: dict[str, Any], included: int, included_term: int
    ) -> int:
        """Install the snapshot carried by ``msg`` and return its last included index."""
        state = dict(msg["state"])
        self.snapshot_last_index = included
        self.snapshot_last_term = included_term
        self.snapshot_state = state
        self.kv = dict(state)
        self.last_applied = included
        self.commit_index = max(self.commit_index, included)
        self._log = ReplicatedLog()
        self._log.compact_to(included, included_term)
        self._trace.emit(
            "install",
            tick=tick,
            node=self.node_id,
            last_index=included,
            last_term=included_term,
            state_digest=state_digest(state),
        )
        return included

    # ------------------------------------------------------------------
    # apply / snapshot / read helpers
    # ------------------------------------------------------------------

    def _apply_committed(self, tick: int) -> None:
        """Apply committed entries in order, emit apply/snapshot events and resolve reads."""
        while self.last_applied < self.commit_index:
            index = self.last_applied + 1
            entry = self._log.entry_at(index)
            result = apply_command(self.kv, entry.command)
            self.last_applied = index
            self._trace.emit(
                "apply",
                tick=tick,
                node=self.node_id,
                index=index,
                term=entry.term,
                command=entry.command,
                result=result,
            )
            interval = self.config.snapshot_interval
            if (
                interval > 0
                and self.last_applied - self.snapshot_last_index >= interval
            ):
                self._take_snapshot(tick, entry.term)
        self._read_barrier.resolve(tick, self.kv, self.last_applied)

    def _take_snapshot(self, tick: int, term: int) -> None:
        """Compact the log up to ``last_applied`` and emit a ``snapshot`` event."""
        state = dict(self.kv)
        self.snapshot_state = state
        self.snapshot_last_index = self.last_applied
        self.snapshot_last_term = term
        self._log.compact_to(self.last_applied, term)
        self._trace.emit(
            "snapshot",
            tick=tick,
            node=self.node_id,
            last_index=self.last_applied,
            last_term=term,
            state_digest=state_digest(state),
        )

    # ------------------------------------------------------------------
    # elections and read confirmation
    # ------------------------------------------------------------------

    def _on_request_vote(self, tick: int, src: str, msg: dict[str, Any]) -> None:
        """Handle a RequestVote RPC: update term, check log up-to-date and vote once."""
        term = msg["term"]
        if term > self.current_term:
            self._step_down(tick, term, None)
        elif term < self.current_term:
            self._send(
                self.node_id, src, messages.request_vote_reply(self.current_term, False)
            )
            return
        granted = self._should_grant_vote(msg)
        if granted:
            self.voted_for = msg["candidate"]
            self.election_deadline = tick + self._timeout()
        self._send(
            self.node_id, src, messages.request_vote_reply(self.current_term, granted)
        )

    def _should_grant_vote(self, msg: dict[str, Any]) -> bool:
        """Return True when the candidate's log is up-to-date and this node may vote."""
        candidate = msg["candidate"]
        if self.voted_for is not None and self.voted_for != candidate:
            return False
        if self.leader_id is not None and self.leader_id != candidate:
            return False
        my_last_term = self._log.last_term()
        my_last_index = self._log.last_index()
        candidate_last_term = msg["last_log_term"]
        candidate_last_index = msg["last_log_index"]
        if candidate_last_term != my_last_term:
            return candidate_last_term > my_last_term
        return candidate_last_index >= my_last_index

    def _on_request_vote_reply(self, tick: int, src: str, msg: dict[str, Any]) -> None:
        """Count a granted vote and become leader once a majority is reached."""
        term = msg["term"]
        if term > self.current_term:
            self._step_down(tick, term, None)
            return
        if self.role != "candidate" or term != self.current_term:
            return
        if not msg["vote_granted"]:
            return
        self.votes.add(src)
        if len(self.votes) >= self._quorum():
            self._become_leader(tick)

    def _on_confirm_leader(self, tick: int, src: str, msg: dict[str, Any]) -> None:
        """Answer a ReadIndex leadership confirmation from the current leader."""
        term = msg["term"]
        read_seq = msg["read_seq"]
        if term < self.current_term:
            reply = messages.confirm_leader_reply(self.current_term, False, read_seq)
            self._send(self.node_id, src, reply)
            return
        if term > self.current_term or self.role != "follower":
            self._step_down(tick, term, msg["leader"])
        elif self.leader_id != msg["leader"]:
            self.leader_id = msg["leader"]
            self._emit_role(tick)
        self.election_deadline = tick + self._timeout()
        reply = messages.confirm_leader_reply(self.current_term, True, read_seq)
        self._send(self.node_id, src, reply)

    def _on_confirm_leader_reply(
        self, tick: int, src: str, msg: dict[str, Any]
    ) -> None:
        """Record a confirmation and resolve reads once a majority confirmed."""
        term = msg["term"]
        if term > self.current_term:
            self._step_down(tick, term, None)
            return
        if self.role != "leader" or term != self.current_term or not msg["ok"]:
            return
        self._read_barrier.on_confirm_reply(
            tick, src, msg["read_seq"], self._quorum(), self.kv, self.last_applied
        )
