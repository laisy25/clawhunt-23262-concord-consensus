"""Replicated log storage for CONCORD.

The log stores contiguous entries above a compacted snapshot base.  This
starter implementation keeps entries in one list and looks entries up by
linear scan; that is simple to read, but it makes every index lookup cost
O(entries) instead of O(1).
"""

from __future__ import annotations

from concord.model import Entry, LogError


class ReplicatedLog:
    """Contiguous log of :class:`Entry` values above a snapshot base index."""

    def __init__(self) -> None:
        """Create an empty log with base index/term ``0``."""
        self._entries: list[Entry] = []
        self._base_index = 0
        self._base_term = 0

    @property
    def base_index(self) -> int:
        """Index of the last entry included in the node's snapshot (0 if none)."""
        return self._base_index

    @property
    def base_term(self) -> int:
        """Term of the entry at :attr:`base_index` (0 if no snapshot)."""
        return self._base_term

    def entries(self) -> list[Entry]:
        """Return the live (non-compacted) entry list in index order."""
        return self._entries

    def last_index(self) -> int:
        """Return the highest log index, or the snapshot base index when empty."""
        return self._base_index + len(self._entries)

    def last_term(self) -> int:
        """Return the term of the highest log index (snapshot base term when empty)."""
        if self._entries:
            return self._entries[-1].term
        return self._base_term

    def entry_at(self, index: int) -> Entry:
        """Return the entry at absolute ``index`` or raise :class:`KeyError`."""
        for entry in self._entries:
            if entry.index == index:
                return entry
        raise KeyError(index)

    def term_at(self, index: int) -> int:
        """Return the term at ``index`` (``0`` for index 0, snapshot base supported)."""
        if index == 0:
            return 0
        if index == self._base_index:
            return self._base_term
        return self.entry_at(index).term

    def first_index_of_term(self, term: int) -> int:
        """Return the first index whose term is ``term``; raise ``KeyError`` if absent."""
        if self._base_term == term:
            return self._base_index
        for entry in self._entries:
            if entry.term == term:
                return entry.index
        raise KeyError(term)

    def last_index_of_term(self, term: int) -> int | None:
        """Return the last index whose term is ``term``, or ``None`` if absent."""
        found: int | None = self._base_index if self._base_term == term else None
        for entry in self._entries:
            if entry.term == term:
                found = entry.index
        return found

    def suffix(self, start: int, end: int) -> list[Entry]:
        """Return entries with ``start <= index <= end`` in index order."""
        if end < start:
            return []
        return [entry for entry in self._entries if start <= entry.index <= end]

    def append(self, entry: Entry) -> None:
        """Append ``entry``; raise :class:`LogError` unless it is the next index."""
        if entry.index != self.last_index() + 1:
            raise LogError(f"non-contiguous append {entry.index} after {self.last_index()}")
        self._entries.append(entry)

    def truncate_from(self, index: int) -> None:
        """Drop every entry with ``index >= given index`` (suffix truncation)."""
        if index <= self._base_index:
            raise LogError(f"cannot truncate at or below snapshot base {self._base_index}")
        self._entries = [entry for entry in self._entries if entry.index < index]

    def compact_to(self, index: int, term: int) -> None:
        """Drop entries up to ``index`` and move the snapshot base to it."""
        if index < self._base_index:
            raise LogError(f"cannot compact backwards from {self._base_index} to {index}")
        self._entries = [entry for entry in self._entries if entry.index > index]
        self._base_index = index
        self._base_term = term
