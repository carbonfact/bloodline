"""The printed form of lineage: one dict per row, for a consumer that reads or stores it."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .constants import DATA_LINEAGE_COLUMN
from .layout import held, lineage_names
from .reading import drop
from .registry import NO_ENTRY, NO_SOURCE, decode
from .source import Source
from .writing import with_lineage


def as_dicts(table: pd.DataFrame) -> pd.Series:
    """One `{field: {"source_type": ..., "source_metadata": ...}}` dictionary per row, holding the
    fields the row has a source for. Cells that read the same source share one dictionary, so
    copy one before editing it."""
    lineage = held(table)
    if not lineage.fields:
        return pd.Series([{} for _ in range(len(table))], index=table.index, dtype=object)
    fields, codes = np.array(lineage.fields, dtype=object), lineage.codes(na=NO_ENTRY)
    # a row's fields mostly share one code, so each distinct code is decoded once over all fields
    positions, distinct = pd.factorize(codes.ravel())
    printed = np.empty(len(distinct), dtype=object)
    printed[:] = [None if source is None else _plain(source) for source in decode(np.asarray(distinct))]
    sources = printed[positions].reshape(codes.shape)
    present = codes > NO_SOURCE
    dicts = np.empty(len(table), dtype=object)
    # the rows holding the same fields share one key list, so each dict is one `zip`
    for rows in pd.DataFrame(present).groupby(list(range(len(fields))), sort=False).indices.values():
        has = np.flatnonzero(present[rows[0]])
        keys = fields[has].tolist()
        dicts[rows] = [dict(zip(keys, row, strict=True)) for row in sources[np.ix_(rows, has)].tolist()]
    return pd.Series(dicts, index=table.index, dtype=object)


def _plain(source: Source) -> dict:
    """`source` as the dict a file holds, without an empty `source_metadata`."""
    printed: dict = {"source_type": source.source_type}
    if source.source_metadata:
        printed["source_metadata"] = source.source_metadata
    return printed


def with_dict_column(table: pd.DataFrame) -> pd.DataFrame:
    """`table` with its lineage as one `data_lineage` dict column and no code column, the form to
    write to a file: it reads without the registry."""
    printed = table.drop(columns=lineage_names(table.columns))
    printed[DATA_LINEAGE_COLUMN] = as_dicts(table).to_numpy()
    return printed


def from_dict_column(table: pd.DataFrame) -> pd.DataFrame:
    """The inverse of `with_dict_column`: `table` with the lineage its `data_lineage` dict column
    holds in code columns, registered in the current registry."""
    return with_lineage(drop(table), table[DATA_LINEAGE_COLUMN])
