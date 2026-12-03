"""The registry: the sources codes name, the source maps rows share, and the row maps.

A code is one int64: its high 32 bits a source `sid`, its low 32 bits its `row_number` plus one,
0 when the source names no row or the row is read off the table's rows column. A source map is a
field tuple and one code per field. Codes and ids are copied across tables, merges and concats, so
every table reads them against the same registry.
"""

from __future__ import annotations

import contextlib
import contextvars
import copy
import itertools
import threading
from collections.abc import Callable, Iterator
from typing import TypeVar

import numpy as np

from .source import Source

K = TypeVar("K")
V = TypeVar("V")

ROW_BITS = 32
ROW_MASK = (1 << ROW_BITS) - 1
# The metadata key that holds a source's row, the one part of a source a row does not share.
ROW_NUMBER = "row_number"
# A field present with a None source: reads as none, yet wins a merge until an update clears it.
NO_SOURCE = 0
# A field the row has no entry for. Every negative code reads as no source.
NO_ENTRY = -1
# A field pandas filled: a concat, a reindex or an outer merge.
NA = -2
# A source map id carries its registry's tag above the index bits, so a table read against another
# registry raises instead of reading that registry's entries.
_TAGS = itertools.count()


class Registry:
    def __init__(self) -> None:
        self.tag = next(_TAGS) << ROW_BITS
        self.sources: list[Source | None] = [None]
        self.has_row: list[bool] = [False]
        self.source_ids: dict[tuple, int] = {}
        self.source_maps: list[tuple[tuple[str, ...], np.ndarray]] = []
        self.source_map_ids: dict[tuple[tuple[str, ...], bytes], int] = {}
        # the codes of a row read from two files or more, the one thing a single code cannot hold
        self.row_maps: list[tuple[int, ...]] = []
        self.row_map_ids: dict[tuple[int, ...], int] = {}
        # loaders may stamp their files from a thread pool
        self.lock = threading.Lock()

    def intern(self, table: dict[K, V], key: K, make: Callable[[], V]) -> V:
        """`table[key]`, made and registered on first use."""
        value = table.get(key)
        if value is None:
            with self.lock:
                value = table.get(key)
                if value is None:
                    value = table[key] = make()
        return value


# The process's registry serves a process that runs one pipeline; a process that runs many gives
# each its own through `scope`.
_PROCESS = Registry()
_CURRENT: contextvars.ContextVar[Registry | None] = contextvars.ContextVar("bloodline_registry", default=None)


def current() -> Registry:
    return _CURRENT.get() or _PROCESS


@contextlib.contextmanager
def scope() -> Iterator[None]:
    """A registry of its own for what runs inside, dropped on exit with every entry it holds.
    A table it encoded raises when read after exit, so nothing inside may hand one out."""
    token = _CURRENT.set(Registry())
    try:
        yield
    finally:
        _CURRENT.reset(token)


def encode(source: Source | None) -> int:
    """The code of `source`, `NO_SOURCE` for None."""
    if source is None:
        return NO_SOURCE
    row = source.source_metadata.get(ROW_NUMBER)
    # row part 0 marks a row read off the rows column, so a row below 0 would read as another
    if row is not None and not 0 <= int(row) < ROW_MASK:
        raise ValueError(f"row_number {row} is outside what a lineage code holds")
    without_row = [(k, None if k == ROW_NUMBER else v) for k, v in source.source_metadata.items()]
    entries = current()

    def register() -> int:
        # deep, so a caller editing a nested value edits no registered source
        entries.sources.append(Source(source_type=source.source_type, source_metadata=copy.deepcopy(dict(without_row))))
        entries.has_row.append(row is not None)
        return len(entries.sources) - 1

    key = (source.source_type, repr(without_row), row is not None)
    sid = entries.intern(entries.source_ids, key, register)
    return (sid << ROW_BITS) | (0 if row is None else int(row) + 1)


def decode(codes: np.ndarray) -> np.ndarray:
    """The source of each of `codes` (distinct; a negative one reads as None), each a copy so that
    a caller editing its metadata edits no registered source."""
    sources, has_row = current().sources, current().has_row
    decoded = np.full(len(codes), None, dtype=object)
    ids = codes >> ROW_BITS
    for sid in np.unique(ids[codes >= 0]).tolist():
        at, source = np.flatnonzero(ids == sid), sources[sid]
        if source is None:
            continue
        # a source with rows holds `row_number`, so setting it keeps the key where the source had it
        rows = ((codes[at] & ROW_MASK) - 1).tolist() if has_row[sid] else [None] * len(at)
        decoded[at] = [
            Source(
                source_type=source.source_type,
                source_metadata={**source.source_metadata, **({} if row is None else {ROW_NUMBER: row})},
            )
            for row in rows
        ]
    return decoded


def source_map_id(fields: tuple[str, ...], codes: np.ndarray) -> int:
    entries = current()

    def register() -> int:
        stored = codes.copy()
        stored.flags.writeable = False
        entries.source_maps.append((fields, stored))
        return entries.tag | (len(entries.source_maps) - 1)

    return entries.intern(entries.source_map_ids, (fields, codes.tobytes()), register)


def source_map(pid: int) -> tuple[tuple[str, ...], np.ndarray]:
    """The fields and codes of source map `pid`; the codes are never written to."""
    entries = current()
    if pid & ~ROW_MASK != entries.tag:
        raise ValueError(f"source map {pid} belongs to another registry: a table read outside the scope that wrote it")
    return entries.source_maps[pid & ROW_MASK]


def row_map_ids(keys: list[tuple[int, ...]]) -> np.ndarray:
    """The row map id of each of `keys`, a row's codes in `sid` order, registering the new ones."""
    entries = current()
    with entries.lock:
        for key in keys:
            if key not in entries.row_map_ids:
                entries.row_map_ids[key] = len(entries.row_maps)
                entries.row_maps.append(key)
        return np.array([entries.row_map_ids[key] for key in keys], dtype="int64")


def row_map(mid: int) -> tuple[int, ...]:
    return current().row_maps[mid]
