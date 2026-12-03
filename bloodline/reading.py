"""Every read of a table's lineage: which columns hold it, and the source of a field on a row.

A row with no source for a field reads as None, whether the field is absent from its lineage or
present with a None source.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from typing import TypeVar

import numpy as np
import pandas as pd

from . import registry
from .constants import DATA_LINEAGE_COLUMN
from .layout import PREFIX, field_code, has_row, held, sids
from .registry import NO_ENTRY, ROW_MASK, ROW_NUMBER, decode
from .source import Source, SourceType

T = TypeVar("T")


def is_lineage_column(name: object) -> bool:
    """Whether a column holds lineage rather than data: a code column, or the printed dict column."""
    return name == DATA_LINEAGE_COLUMN or (isinstance(name, str) and name.startswith(PREFIX))


def lineage_column_names(table: pd.DataFrame) -> list[str]:
    """The columns of `table` that hold lineage, to leave out of a drop, a dedup or a copy."""
    return [name for name in table.columns if is_lineage_column(name)]


def has_lineage(table: pd.DataFrame) -> bool:
    return bool(lineage_column_names(table))


def drop(table: pd.DataFrame) -> pd.DataFrame:
    """`table` without its lineage."""
    return table.drop(columns=lineage_column_names(table))


def tracked_fields(table: pd.DataFrame) -> list[str]:
    """The fields some row of `table` has a lineage entry for."""
    return list(held(table).fields)


def field_source(row: Mapping | pd.Series, field: str) -> Source | None:
    """The source of `field` on one row (a record or a `pd.Series`), or None."""
    return decode(np.array([field_code(row, field)], dtype="int64"))[0]


def source_types(table: pd.DataFrame, field: str) -> pd.Series:
    """The source type of `field` on each row, None where the row has no source for it."""
    return _per_source(table, field, lambda source: source.source_type)


def source_metadata(table: pd.DataFrame, field: str, key: str) -> pd.Series:
    """`source_metadata[key]` of `field` on each row, None where either is missing."""
    if key == ROW_NUMBER:
        codes = _codes(table, field)
        rows = np.where(has_row(sids(codes)), (codes & ROW_MASK) - 1, -1)
        numbers = rows.astype(object)
        numbers[rows < 0] = None
        return pd.Series(numbers, index=table.index, dtype=object)
    return _per_source(table, field, lambda source: source.source_metadata.get(key))


def _codes(table: pd.DataFrame, field: str) -> np.ndarray:
    return held(table).codes([field], na=NO_ENTRY)[:, 0]


def _per_source(table: pd.DataFrame, field: str, value: Callable[[Source], object]) -> pd.Series:
    """`value` of the source of `field` on each row, None where it has none (the trailing None)."""
    sources = list(registry.current().sources)
    # filled one by one: numpy would spread a list value over a second axis
    looked_up = np.full(len(sources) + 1, None, dtype=object)
    for sid, source in enumerate(sources):
        looked_up[sid] = source and value(source)
    return pd.Series(looked_up[sids(_codes(table, field))], index=table.index, dtype=object)


def any_field_has_type(table: pd.DataFrame, source_type: str | SourceType) -> pd.Series:
    """Per row, whether any field's source has `source_type`."""
    wanted = source_type.value if isinstance(source_type, SourceType) else source_type
    lineage = held(table)
    is_type = np.array([t is not None and t.source_type == wanted for t in registry.current().sources] + [False])
    return pd.Series(is_type[sids(lineage.maps)].any(axis=1)[lineage.group], index=table.index)


def source_type_counts(table: pd.DataFrame) -> dict[tuple[str, str], int]:
    """Per (field, source type), how many rows have a source of that type for that field."""
    lineage = held(table)
    weight = np.bincount(lineage.group, minlength=len(lineage.maps))
    counts: dict[tuple[str, str], int] = {}
    for k, field in enumerate(lineage.fields):
        sid = sids(lineage.maps[:, k])
        per_sid = np.bincount(sid[sid >= 0], weights=weight[sid >= 0])
        for found in np.flatnonzero(per_sid).tolist():
            if (source := registry.current().sources[found]) is not None:
                key = (field, str(source.source_type))
                counts[key] = counts.get(key, 0) + int(per_sid[found])
    return counts


def map_sources(
    table: pd.DataFrame, fields: Collection[str], value: Callable[[Source | None], T]
) -> dict[str, pd.Series]:
    """Per field of `fields` some row has an entry for, `value` of each row's source, None where
    it has none; `value` runs once per distinct source, and gets None for an entry with none."""
    lineage = held(table)
    names = [field for field in lineage.fields if field in fields]
    codes = lineage.codes(names, na=NO_ENTRY)
    positions, distinct = pd.factorize(codes.ravel())
    cells = np.empty(len(distinct), dtype=object)
    for i, (code, source) in enumerate(zip(distinct.tolist(), decode(np.asarray(distinct)), strict=True)):
        cells[i] = None if code < 0 else value(source)
    mapped = cells[positions].reshape(codes.shape)
    # typed object, so that pandas infers no string column and keeps each None
    return {field: pd.Series(mapped[:, j], index=table.index, dtype=object) for j, field in enumerate(names)}
