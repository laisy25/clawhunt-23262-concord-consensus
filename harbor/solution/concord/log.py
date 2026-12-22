"""Optimised replicated log storage for CONCORD.

The log keeps entries in one list above the compacted snapshot base, but every
index lookup is now O(1) offset arithmetic and term lookups use two index maps
(``term -> first index`` and ``term -> last index``).  All observable behaviour
is unchanged: entries are still contiguous, truncation is still suffix-only
and compaction still moves the base forward.
"""

from __future__ import annotations

from concord.model import Entry, LogError


class ReplicatedLog:
    """Contiguous log of :class:`Entry` values with O(1) index and term lookups."""

    def __init__(self) -> None:
        """Create an empty log with base index/term ``0``."""
        self._entries: list[Entry] = []
        self._base_index = 0
        self._base_term = 0
        self._term_first: dict[int, int] = {}
        self._term_last: dict[int, int] = {}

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

    def _offset(self, index: int) -> int:
        """Translate an absolute index to a list offset, raising ``KeyError`` when absent."""
        offset = index - self._base_index - 1
        if offset < 0 or offset >= len(self._entries):
            raise KeyError(index)
        return offset

    def entry_at(self, index: int) -> Entry:
        """Return the entry at absolute ``index`` or raise :class:`KeyError`."""
        return self._entries[self._offset(index)]

    def term_at(self, index: int) -> int:
        """Return the term at ``index`` (``0`` for index 0, snapshot base supported)."""
        if index == 0:
            return 0
        if index == self._base_index:
            return self._base_term
        return self._entries[self._offset(index)].term

    def first_index_of_term(self, term: int) -> int:
        """Return the first index whose term is ``term``; raise ``KeyError`` if absent."""
        index = self._term_first.get(term)
        if index is None:
            raise KeyError(term)
        return index

    def last_index_of_term(self, term: int) -> int | None:
        """Return the last index whose term is ``term``, or ``None`` if absent."""
        return self._term_last.get(term)

    def _rebuild_term_maps(self) -> None:
        """Rebuild both term index maps from the snapshot base and live entries."""
        self._term_first = {}
        self._term_last = {}
        if self._base_index > 0:
            self._term_first[self._base_term] = self._base_index
            self._term_last[self._base_term] = self._base_index
        for entry in self._entries:
            if entry.term not in self._term_first:
                self._term_first[entry.term] = entry.index
            self._term_last[entry.term] = entry.index

    def suffix(self, start: int, end: int) -> list[Entry]:
        """Return entries with ``start <= index <= end`` in index order."""
        low = start - self._base_index - 1
        high = end - self._base_index - 1
        low = max(low, 0)
        if high >= len(self._entries):
            high = len(self._entries) - 1
        if high < low:
            return []
        return self._entries[low : high + 1]

    def append(self, entry: Entry) -> None:
        """Append ``entry``; raise :class:`LogError` unless it is the next index."""
        if entry.index != self.last_index() + 1:
            raise LogError(
                f"non-contiguous append {entry.index} after {self.last_index()}"
            )
        self._entries.append(entry)
        if entry.term not in self._term_first:
            self._term_first[entry.term] = entry.index
        self._term_last[entry.term] = entry.index

    def truncate_from(self, index: int) -> None:
        """Drop every entry with ``index >= given index`` (suffix truncation)."""
        if index <= self._base_index:
            raise LogError(
                f"cannot truncate at or below snapshot base {self._base_index}"
            )
        offset = index - self._base_index - 1
        if offset < len(self._entries):
            del self._entries[offset:]
        self._rebuild_term_maps()

    def compact_to(self, index: int, term: int) -> None:
        """Drop entries up to ``index`` and move the snapshot base to it."""
        if index < self._base_index:
            raise LogError(
                f"cannot compact backwards from {self._base_index} to {index}"
            )
        offset = index - self._base_index
        if offset > 0:
            del self._entries[:offset]
        self._base_index = index
        self._base_term = term
        self._rebuild_term_maps()
