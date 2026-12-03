"""A table's lineage: two `Int64` columns on the frame, and the form the operations work on.

- `data_lineage__source_map`: the row's source map id. A code of the map whose row part is 0, for
  a source that names rows, reads its row off the rows column; any other code is whole.
- `data_lineage__rows`: the file rows the row reads. One file: its row plus one. Two or more:
  `-(id + 1)` of the row map holding their codes in `sid` order. 0: none.

In memory (`Lineage`), every operation works once per distinct source map, or pair of them, and
moves two integers per row.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import registry
from .constants import DATA_LINEAGE_COLUMN
from .registry import NA, NO_ENTRY, ROW_BITS, ROW_MASK

PREFIX = f"{DATA_LINEAGE_COLUMN}__"
DTYPE = "Int64"
SOURCE_MAP = f"{PREFIX}source_map"
ROWS = f"{PREFIX}rows"
# During a merge or a write: the field is not on that side
MISSING = -3


def sids(codes: np.ndarray) -> np.ndarray:
    """The source of each code, -1 where it has none."""
    return np.where(codes >= 0, codes >> ROW_BITS, -1)


def has_row(sid: np.ndarray) -> np.ndarray:
    """Per source, whether it names a row; False at -1."""
    # the False -1 reads is appended here, since another thread may register meanwhile
    return np.array([*registry.current().has_row, False])[sid]


def relative_sids(codes: np.ndarray) -> np.ndarray:
    """The source each code reads its row off the rows column for, -1 where it does not."""
    sid = sids(codes)
    return np.where(has_row(sid) & ((codes & ROW_MASK) == 0), sid, -1)


def groups(keys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per row of `keys` (rows x columns), its group, and the first row of each group."""
    keys = np.asarray(keys, dtype="int64")
    keys = keys[:, None] if keys.ndim == 1 else keys
    if keys.shape[1] > len(keys):
        # a wide table's few source maps: one sort of the rows, not a factorize per field
        _, first, inverse = np.unique(keys, axis=0, return_index=True, return_inverse=True)
        order = np.argsort(first)
        rank = np.empty_like(order)
        rank[order] = np.arange(len(order))
        return rank[inverse.ravel()], first[order]
    label = np.zeros(len(keys), dtype="int64")
    for column in keys.T:
        codes, uniques = pd.factorize(column)
        label, _ = pd.factorize(label * len(uniques) + codes)
    _, first = np.unique(label, return_index=True)
    return label, first


def _taken(rows: np.ndarray, at: np.ndarray) -> np.ndarray:
    """Per row, its row parts at `at` (rows x k positions), 0 where -1."""
    padded = np.column_stack([rows, np.zeros(len(rows), dtype="int64")])
    return np.take_along_axis(padded, np.where(at < 0, rows.shape[1], at), axis=1)


def _slot_at(slots: np.ndarray, wanted: np.ndarray) -> np.ndarray:
    """Per row of `slots`, the column holding each of `wanted` (rows x k sids), -1 where none."""
    # a -1 column, so a width of 0 has something to compare; a -1 wanted matches nothing
    padded = np.column_stack([slots, np.full(len(slots), -1, dtype="int64")])
    match = (padded[:, None, :] == wanted[:, :, None]) & (wanted >= 0)[:, :, None]
    return np.where(match.any(axis=2), match.argmax(axis=2), -1)


def _slots_of(maps: np.ndarray) -> np.ndarray:
    """Per source map, the sources it reads off the rows column, in `sid` order, -1 padded."""
    # -1 sorts first, so it is sent last instead, and a repeat is sent after it
    unused = np.iinfo("int64").max
    held = np.sort(np.where(relative_sids(maps) < 0, unused, relative_sids(maps)), axis=1)
    held[:, 1:][held[:, 1:] == held[:, :-1]] = unused
    held = np.sort(held, axis=1)
    width = int((held < unused).sum(axis=1).max()) if len(held) else 0
    return np.where(held < unused, held, -1)[:, :width]


class Lineage:
    """`fields`, one code per field of each distinct source map in `maps`, each row's map in
    `group`, and its row parts in `rows`: column k of a row in group g holds the file row of
    source `slots[g, k]`."""

    def __init__(
        self,
        fields: tuple[str, ...],
        maps: np.ndarray,
        group: np.ndarray,
        rows: np.ndarray,
        slots: np.ndarray,
    ) -> None:
        """`slots` says which source each column of `rows` holds per group; the rows are moved
        to each map's own layout, and the maps deduplicated."""
        own = _slots_of(maps)
        rows = _taken(rows, _slot_at(slots, own)[group])
        used = np.bincount(group, minlength=len(maps)) > 0
        relabel = np.cumsum(used) - 1
        relabelled, first = groups(maps[used])
        self.fields = tuple(fields)
        self.maps, self.slots = maps[used][first], own[used][first]
        self.group, self.rows = relabelled[relabel[group]], rows

    def __len__(self) -> int:
        return len(self.group)

    @classmethod
    def blank(cls, n_rows: int) -> Lineage:
        """`n_rows` rows with lineage and no field."""
        maps, rows = np.zeros((1, 0), "int64"), np.zeros((n_rows, 0), "int64")
        return cls((), maps, np.zeros(n_rows, "int64"), rows, maps)

    def at(self, names: list[str] | tuple[str, ...]) -> np.ndarray:
        """The position of each of `names` among the fields, -1 where none."""
        index = {field: k for k, field in enumerate(self.fields)}
        return np.array([index.get(n, -1) for n in names], "int64")

    def codes(self, names: list[str] | None = None, na: int = NA) -> np.ndarray:
        """The codes of `names` (every field by default), `na` where pandas filled, NO_ENTRY where
        the lineage has no such field."""
        at = self.at(self.fields if names is None else names)
        codes = self.picked(np.broadcast_to(at, (len(self.maps), len(at))))
        return np.where(codes == NA, na, codes)

    def picked(self, at: np.ndarray) -> np.ndarray:
        """Per row, the codes of its map's fields at `at` (maps x k positions), NO_ENTRY where -1,
        each with its file row read off the rows column."""
        padded = np.column_stack([self.maps, np.full(len(self.maps), NO_ENTRY, dtype="int64")])
        maps = np.take_along_axis(padded, np.where(at < 0, len(self.fields), at), axis=1)
        return maps[self.group] | _taken(self.rows, _slot_at(self.slots, relative_sids(maps))[self.group])

    def row_of(self, sid: np.ndarray) -> np.ndarray:
        """Per row, the file row its rows column holds for source `sid[row]`, -1 where none."""
        at = _slot_at(self.slots[self.group], sid[:, None])
        return np.where(at[:, 0] >= 0, _taken(self.rows, at)[:, 0], -1)

    def take(self, positions: np.ndarray) -> Lineage:
        """The rows at `positions`, -1 a row pandas filled whole."""
        maps = np.vstack([self.maps, np.full((1, len(self.fields)), NA, dtype="int64")])
        group = np.append(self.group, len(self.maps))[positions]
        rows = np.vstack([self.rows, np.zeros((1, self.rows.shape[1]), dtype="int64")])[positions]
        slots = np.vstack([self.slots, np.full((1, self.slots.shape[1]), -1, dtype="int64")])
        return Lineage(self.fields, maps, group, rows, slots)

    def aligned(self, fields: tuple[str, ...], fill: int) -> Lineage:
        """The same rows over `fields`, a superset of its own, `fill` in a field it lacks."""
        if fields == self.fields:
            return self
        maps = np.full((len(self.maps), len(fields)), fill, dtype="int64")
        index = {field: k for k, field in enumerate(fields)}
        maps[:, [index[f] for f in self.fields]] = self.maps
        return Lineage(fields, maps, self.group, self.rows, self.slots)

    def baked(self, sid: int, where: np.ndarray) -> Lineage:
        """The rows of `where` with their codes for `sid` made whole, so that the file row they
        read can take another value."""
        value = np.where(where, self.row_of(np.full(len(self), sid)), -1)
        if not (value >= 0).any():
            return self
        group, first = groups(np.column_stack([self.group, value]))
        maps = self.maps[self.group[first]].copy()
        on = (relative_sids(maps) == sid) & (value[first] >= 0)[:, None]
        maps[on] |= np.broadcast_to(value[first][:, None], maps.shape)[on]
        return Lineage(self.fields, maps, group, self.rows, self.slots[self.group[first]])


def with_codes(held: Lineage, at: list[int], codes: np.ndarray, where: np.ndarray) -> Lineage:
    """`held` with the fields `at` holding `codes` on `where`, each read off the rows column where
    the row's slots can hold its file row."""
    sid = np.where(where, sids(codes), -1)
    low, held_row = codes & ROW_MASK, held.row_of(sid)
    free = has_row(sid) & (low > 0) & ((held_row < 0) | (held_row == low))
    cells, parts = np.where(free, sid << ROW_BITS, codes), np.where(free, low, 0)
    group, first = groups(np.column_stack([held.group, np.where(where, cells, MISSING)]))
    maps, on = held.maps[held.group[first]].copy(), where[first]
    maps[np.ix_(on, at)] = cells[first][on][:, None]
    slots = np.column_stack([held.slots[held.group[first]], np.where(on, relative_sids(cells[first]), -1)])
    return Lineage(held.fields, maps, group, np.column_stack([held.rows, parts]), slots)


def fuse(left: Lineage, right: Lineage) -> Lineage:
    """Per row and field, `left`'s code unless it has none, then `right`'s; fields in `right`'s
    order, then `left`'s own. A file both sides read at different rows stays at `left`'s."""
    union = tuple(dict.fromkeys([*right.fields, *left.fields]))
    for sid in (set(left.slots.ravel().tolist()) & set(right.slots.ravel().tolist())) - {-1}:
        both = np.full(len(left), sid)
        ours, theirs = left.row_of(both), right.row_of(both)
        right = right.baked(sid, (ours >= 0) & (ours != theirs))
    la, ra = left.aligned(union, MISSING), right.aligned(union, MISSING)
    group, first = groups(np.column_stack([la.group, ra.group]))
    lc, rc = la.maps[la.group[first]], ra.maps[ra.group[first]]
    cells = np.where(np.isin(lc, (NA, NO_ENTRY, MISSING)) & (rc != MISSING), rc, lc)
    slots = np.column_stack([la.slots[la.group[first]], ra.slots[ra.group[first]]])
    rows = np.column_stack([la.rows, ra.rows])
    return Lineage(union, np.where(cells == MISSING, NA, cells), group, rows, slots)


def lineage_names(keys: pd.Index) -> list[str]:
    """The code columns among `keys`, in their order."""
    return [c for c in keys if isinstance(c, str) and c.startswith(PREFIX)]


def held(table: pd.DataFrame) -> Lineage:
    """The lineage `table` holds, blank when it has none."""
    lineage = read(table)
    return Lineage.blank(len(table)) if lineage is None else lineage


def read(table: pd.DataFrame, suffix: str = "") -> Lineage | None:
    """The lineage `table` holds, None when it has none; `suffix` ends the names of one side's
    columns in a merge."""
    if f"{SOURCE_MAP}{suffix}" not in table.columns:
        return None
    group, pids = pd.factorize(_ints(table, f"{SOURCE_MAP}{suffix}", -1))
    entries = [registry.source_map(pid) if pid >= 0 else ((), None) for pid in pids.tolist()]
    # the field sets in the order their first row comes, as a concat puts its frames' columns
    sets = list(dict.fromkeys(over for over, _ in entries))
    fields = tuple(dict.fromkeys(f for over in sets for f in over))
    maps = np.full((len(pids), len(fields)), NA, dtype="int64")
    index = {field: k for k, field in enumerate(fields)}
    for over in sets:
        at = [g for g, (held, _) in enumerate(entries) if held == over]
        if over:
            maps[np.ix_(at, [index[f] for f in over])] = [entries[g][1] for g in at]
    name, rows = f"{ROWS}{suffix}", np.zeros((len(table), 0), dtype="int64")
    if name in table.columns:
        rows = _unpacked(_ints(table, name, 0))
    return Lineage(fields, maps, group.astype("int64"), rows, _slots_of(maps))


def _ints(table: pd.DataFrame, name: str, na: int) -> np.ndarray:
    values = table[name]
    # two columns with one name, as a side-by-side concat leaves them, would each read the same
    # rows column; keeping either would drop the other's sources
    if isinstance(values, pd.DataFrame):
        raise ValueError("a row holds two lineages")
    return values.to_numpy(dtype="int64", na_value=na)


def _unpacked(values: np.ndarray) -> np.ndarray:
    """The rows columns the rows column `values` packs: a row's file row, or its row map's."""
    many = values < 0
    mids, inverse = np.unique(-values[many] - 1, return_inverse=True)
    maps = [registry.row_map(mid) for mid in mids.tolist()]
    width = max(map(len, maps), default=1)
    rows = np.zeros((len(values), width), dtype="int64")
    rows[:, 0] = np.where(values >= 0, values, 0)
    if maps:
        padded = np.array([m + (0,) * (width - len(m)) for m in maps], dtype="int64")
        rows[many] = padded[inverse.ravel()] & ROW_MASK
    return rows


def write(table: pd.DataFrame, lineage: Lineage | None) -> pd.DataFrame:
    """`table` with `lineage` in its code columns, after its other columns; none when None or
    without a field."""
    if lineage is None or not lineage.fields:
        return table.drop(columns=lineage_names(table.columns))
    pids = np.array([registry.source_map_id(lineage.fields, m) for m in lineage.maps], "int64")
    # never null, so a bare `dropna` keeps the rows it kept on the dict column
    columns = {SOURCE_MAP: pids[lineage.group], ROWS: _packed(lineage)}
    written = table.copy(deep=False)
    for name in lineage_names(written.columns):
        del written[name]
    for name, values in columns.items():
        written[name] = pd.array(values, dtype=DTYPE)
    return written


def _packed(lineage: Lineage) -> np.ndarray:
    """The rows column of `lineage`: per row, the one file row it reads plus one, the row map of
    the several it reads, 0 for none."""
    slots = lineage.slots[lineage.group]
    held = (slots >= 0).sum(axis=1)
    packed = np.zeros(len(lineage), dtype="int64")
    one = held == 1
    if lineage.rows.shape[1]:
        packed[one] = lineage.rows[one, 0]
    many = held > 1
    if not many.any():
        return packed
    # each row's sources' codes with its file rows, one row map per distinct, -1 past its sources
    codes = np.where(slots[many] >= 0, (slots[many] << ROW_BITS) | lineage.rows[many], -1)
    distinct, inverse = np.unique(codes, axis=0, return_inverse=True)
    keys = [tuple(code for code in row if code >= 0) for row in distinct.tolist()]
    packed[many] = -(registry.row_map_ids(keys)[inverse.ravel()] + 1)
    return packed


def field_code(row: object, field: str) -> int:
    """`field`'s code on one row (a record or a `pd.Series`), `NO_ENTRY` when it has none."""
    # by pairs, so two columns with one name, as a side-by-side concat leaves them, read as two
    keys, values = zip(*row.items(), strict=True)  # type: ignore[attr-defined]
    lineage = read(pd.DataFrame([values], columns=list(keys)))
    return NO_ENTRY if lineage is None else int(lineage.codes([field], na=NO_ENTRY)[0, 0])
