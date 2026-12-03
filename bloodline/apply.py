"""The update that sources a table's data fields after a step, once per group of rows."""

from __future__ import annotations

from typing import Any

import numpy as np
import numpy.typing as npt
import pandas as pd

from .layout import Lineage, groups, held, lineage_names, write
from .reading import is_lineage_column
from .registry import NA, NO_ENTRY, NO_SOURCE, encode
from .source import Source
from .tracking import is_data_lineage_tracked

__all__ = ["apply_data_lineage"]


def apply_data_lineage(
    table: pd.DataFrame,
    *,
    default_source: Source | dict[str, Any] | None,
    inheritance: dict[str, str] | None = None,
    row_mask: pd.Series | npt.ArrayLike | None = None,
    column_names: list[str] | None = None,
    override: bool = False,
) -> pd.DataFrame:
    """`table` with every filled data field sourced on the rows `row_mask` selects (all by
    default): a field with no source takes the one of the field `inheritance` names for it, else
    `default_source`; `override` gives `default_source` to every field; `column_names` limits the
    fields read. An empty cell has no source, whatever it had."""
    if not is_data_lineage_tracked():
        return table.drop(columns=lineage_names(table.columns))
    wanted = None if column_names is None else set(column_names)
    fields = [c for c in table.columns if (wanted is None or c in wanted) and not is_lineage_column(c)]
    lineage = held(table)
    names = tuple(dict.fromkeys([*lineage.fields, *fields]))
    aligned = lineage.aligned(names, NO_ENTRY)
    grouped = _Groups(table, aligned, _rows(table, row_mask))
    if isinstance(default_source, dict):
        default_source = Source.from_dict(default_source)
    default = None if default_source is None else encode(default_source)
    for field in dict.fromkeys(fields):
        parent = None if override else (inheritance or {}).get(field)
        parent_k = names.index(parent) if parent in lineage.fields else None
        grouped.source(names.index(field), parent_k, default, override)
    cells = grouped.cleared()
    keep = (cells != NO_ENTRY).any(axis=0)
    kept = tuple(n for n, k in zip(names, keep, strict=True) if k)
    slots = aligned.slots[aligned.group[grouped.first]]
    return write(table, Lineage(kept, cells[:, keep], grouped.group, aligned.rows, slots))


def _rows(table: pd.DataFrame, row_mask: pd.Series | npt.ArrayLike | None) -> np.ndarray:
    """`row_mask` as a positional bool array, the rows `table.loc[row_mask]` selects."""
    if row_mask is None:
        return np.ones(len(table), dtype=bool)
    rows = np.zeros(len(table), dtype=bool)
    rows[pd.Series(np.arange(len(table)), index=table.index).loc[row_mask].to_numpy()] = True
    return rows


class _Groups:
    """The rows of an update grouped by their source map, whether the mask selects them and which
    fields are empty on them, with one row of codes per group."""

    def __init__(self, table: pd.DataFrame, lineage: Lineage, rows: np.ndarray) -> None:
        data = set(table.columns)
        # which of the fields read here are empty, one column each, on the rows asked only: an
        # update reads no other row's emptiness
        read = [f for f in lineage.fields if f in data]
        self.at = {f: i for i, f in enumerate(read)}
        # every row, the usual case, as a slice: a column taken whole is not copied
        asked = slice(None) if rows.all() else np.flatnonzero(rows)
        empty = np.zeros((len(table), len(read)), dtype=bool)
        for i, f in enumerate(read):
            empty[asked, i] = empty_cells(table[f].iloc[asked])
        # a row's emptiness as one integer per 64 fields, and its source map and mask as one, so
        # grouping hashes a few key columns rather than one per byte of flags
        bits = np.packbits(empty, axis=1)
        bits = np.pad(bits, ((0, 0), (0, -bits.shape[1] % 8))).view(np.int64)
        self.group, self.first = groups(np.column_stack([lineage.group * 2 + rows, bits]))
        self.fields = lineage.fields
        self.cells = lineage.maps[lineage.group[self.first]].copy()
        self.in_rows, self.empties = rows[self.first], empty[self.first]
        self.cells[self.cells == NA] = NO_ENTRY
        self.cells[self.in_rows[:, None] & (self.cells == NO_SOURCE)] = NO_ENTRY
        self.before = self.cells.copy()

    def source(self, k: int, parent_k: int | None, default: int | None, override: bool) -> None:
        """Field `k` given its parent's source, else `default`, where it has a value and no
        source (any source with `override`)."""
        unsourced = self.in_rows & ~self.empties[:, self.at[self.fields[k]]]
        if not override:
            unsourced &= self.before[:, k] == NO_ENTRY
        if parent_k is not None:
            inherited = unsourced & (self.before[:, parent_k] != NO_ENTRY)
            self.cells[inherited, k] = self.before[inherited, parent_k]
            unsourced &= ~inherited
        if default is not None:
            self.cells[unsourced, k] = default

    def cleared(self) -> np.ndarray:
        """The codes, with no entry where a selected row's field is empty or not a column."""
        for k, field in enumerate(self.fields):
            at = self.at.get(field)
            empty = self.empties[:, at] if at is not None else True
            self.cells[self.in_rows & empty, k] = NO_ENTRY
        return self.cells


# What `pd.api.types.infer_dtype` names an object column that holds no list or set.
_SCALAR_KINDS = frozenset({"empty", "string", "integer", "floating", "boolean", "decimal"})


def empty_cells(values: pd.Series | pd.DataFrame) -> np.ndarray:
    """Per row, whether the cell holds no value: NA, NaN, or an empty list, tuple or set. Of two
    columns with one name, the last is read."""
    if isinstance(values, pd.DataFrame):
        values = values.iloc[:, -1]
    if pd.api.types.is_float_dtype(values.dtype):
        # A nullable float column can hold a NaN its mask does not flag (0 / 0): `isna` misses it.
        return np.isnan(values.to_numpy(dtype="float64", na_value=np.nan))
    empty = values.isna().to_numpy(dtype=bool, copy=True)
    if values.dtype == object and pd.api.types.infer_dtype(values) not in _SCALAR_KINDS:
        # an NA cell is empty already, so only the others are read one by one
        filled = np.flatnonzero(~empty)
        empty[filled] = [_is_empty(value) for value in values.to_numpy()[filled]]
    return empty


def _is_empty(value: object) -> bool:
    # a tuple of types, as a union is several times slower to check, once per cell
    if isinstance(value, (set, list, tuple)):
        return not value
    # An array of one NA is empty; one whose truth value is ambiguous is filled.
    try:
        return bool(pd.isna(value))
    except (ValueError, TypeError):
        return False
