"""Canonical wire message constructors for CONCORD RPCs.

Every message is a plain ``dict`` with a fixed set of keys.  The same dict is
recorded verbatim in the trace under ``send`` events and is treated as
read-only by receivers; handlers must never mutate an incoming message.
"""

from __future__ import annotations

from typing import Any

REQUEST_VOTE = "RequestVote"
REQUEST_VOTE_REPLY = "RequestVoteReply"
APPEND_ENTRIES = "AppendEntries"
APPEND_ENTRIES_REPLY = "AppendEntriesReply"
CONFIRM_LEADER = "ConfirmLeader"
CONFIRM_LEADER_REPLY = "ConfirmLeaderReply"
INSTALL_SNAPSHOT = "InstallSnapshot"
INSTALL_SNAPSHOT_REPLY = "InstallSnapshotReply"


def request_vote(
    term: int, candidate: str, last_log_index: int, last_log_term: int
) -> dict[str, Any]:
    """Build a ``RequestVote`` RPC."""
    return {
        "rpc": REQUEST_VOTE,
        "term": term,
        "candidate": candidate,
        "last_log_index": last_log_index,
        "last_log_term": last_log_term,
    }


def request_vote_reply(term: int, vote_granted: bool) -> dict[str, Any]:
    """Build a ``RequestVoteReply`` RPC."""
    return {"rpc": REQUEST_VOTE_REPLY, "term": term, "vote_granted": vote_granted}


def append_entries(
    term: int,
    leader: str,
    prev_log_index: int,
    prev_log_term: int,
    entries: list[list[Any]],
    leader_commit: int,
) -> dict[str, Any]:
    """Build an ``AppendEntries`` RPC; ``entries`` are ``[index, term, command]``."""
    return {
        "rpc": APPEND_ENTRIES,
        "term": term,
        "leader": leader,
        "prev_log_index": prev_log_index,
        "prev_log_term": prev_log_term,
        "entries": entries,
        "leader_commit": leader_commit,
    }


def append_entries_reply(
    term: int,
    success: bool,
    match_index: int = 0,
    conflict_index: int = 0,
    conflict_term: int = 0,
) -> dict[str, Any]:
    """Build an ``AppendEntriesReply`` RPC with optional conflict hints."""
    return {
        "rpc": APPEND_ENTRIES_REPLY,
        "term": term,
        "success": success,
        "match_index": match_index,
        "conflict_index": conflict_index,
        "conflict_term": conflict_term,
    }


def confirm_leader(term: int, leader: str, read_seq: int) -> dict[str, Any]:
    """Build a ``ConfirmLeader`` RPC used by the ReadIndex barrier."""
    return {"rpc": CONFIRM_LEADER, "term": term, "leader": leader, "read_seq": read_seq}


def confirm_leader_reply(term: int, ok: bool, read_seq: int) -> dict[str, Any]:
    """Build a ``ConfirmLeaderReply`` RPC."""
    return {"rpc": CONFIRM_LEADER_REPLY, "term": term, "ok": ok, "read_seq": read_seq}


def install_snapshot(
    term: int,
    leader: str,
    last_included_index: int,
    last_included_term: int,
    state: dict[str, Any],
    state_digest: str,
) -> dict[str, Any]:
    """Build an ``InstallSnapshot`` RPC carrying the full applied state."""
    return {
        "rpc": INSTALL_SNAPSHOT,
        "term": term,
        "leader": leader,
        "last_included_index": last_included_index,
        "last_included_term": last_included_term,
        "state": state,
        "state_digest": state_digest,
    }


def install_snapshot_reply(
    term: int, success: bool, match_index: int = 0
) -> dict[str, Any]:
    """Build an ``InstallSnapshotReply`` RPC."""
    return {
        "rpc": INSTALL_SNAPSHOT_REPLY,
        "term": term,
        "success": success,
        "match_index": match_index,
    }
