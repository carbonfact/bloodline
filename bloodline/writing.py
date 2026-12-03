"""The writes that give rows a lineage: a loader's stamp, one field's sources, a dict per row."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import numpy as np
import pandas as pd

from . import registry
from .layout import Lineage, held, with_codes, write
from .reading import drop, is_lineage_column
from .registry import NO_ENTRY, ROW_BITS, encode
from .source import Source


def stamp(table: pd.DataFrame, fields: Iterable[str], source: Source) -> pd.DataFrame:
    """`table` with each of `fields` read from `source`. A source whose metadata holds a
    `row_number` names that row on the first row of `table`, and the next one on each row after."""
    names, code, lineage = [f for f in fields if not is_lineage_column(f)], encode(source), held(table)
    lineage = lineage.aligned(tuple(dict.fromkeys([*lineage.fields, *names])), NO_ENTRY)
    codes = code + np.arange(len(table), dtype="int64") * registry.current().has_row[code >> ROW_BITS]
    every = np.ones(len(table), dtype=bool)
    return write(table, with_codes(lineage, lineage.at(names).tolist(), codes, every))


def set_sources(table: pd.DataFrame, field: str, sources: pd.Series, rows: pd.Series) -> pd.DataFrame:
    """`table` with `field`'s source set to `sources` on `rows`, both by position; a None source
    leaves the row without one."""
    on = rows.to_numpy(dtype=bool, na_value=False)
    lineage = held(table)
    if field not in lineage.fields:
        lineage = lineage.aligned((*lineage.fields, field), NO_ENTRY)
    values = np.full(len(table), NO_ENTRY, dtype="int64")
    values[on] = [NO_ENTRY if source is None else encode(_source(source)) for source in sources.to_numpy()[on]]
    return write(table, with_codes(lineage, [lineage.fields.index(field)], values, on))


def with_lineage(table: pd.DataFrame, lineage: Iterable[Any]) -> pd.DataFrame:
    """`table` with one `{field: source}` dict per row as its lineage, each source a `Source` or
    its `to_dict` form; anything but a dict reads as a row with no lineage."""
    rows: list[dict[str, Any]] = [d if isinstance(d, dict) else {} for d in lineage]
    names: tuple[str, ...] = tuple(dict.fromkeys(field for row in rows for field in row))
    held_ = Lineage.blank(len(table)).aligned(names, NO_ENTRY)
    for k, field in enumerate(names):
        values = np.array(
            [encode(_source(row[field])) if row.get(field) is not None else NO_ENTRY for row in rows], dtype="int64"
        )
        held_ = with_codes(held_, [k], values, values != NO_ENTRY)
    return write(drop(table), held_)


def _source(source: Source | dict) -> Source:
    return source if isinstance(source, Source) else Source.from_dict(source)
