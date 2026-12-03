"""The merge that fuses each field's lineage, the left side winning."""

from __future__ import annotations

import typing
from collections.abc import Callable

import pandas as pd

from .layout import fuse, lineage_names, read, write
from .tracking import is_data_lineage_tracked

_RIGHT = "\x00right"
# Read at import, before any `Lineage` decorator swaps `pd.merge` for the fused one.
_PANDAS_MERGE = pd.merge


def fused_merge(left: object, right: object, do_merge: Callable[[typing.Any, typing.Any], pd.DataFrame]):
    """`do_merge(left, right)` with each field's lineage fused: per row and field, the left
    side's source unless it has none, then the right side's."""
    if not (isinstance(left, pd.DataFrame) and isinstance(right, pd.DataFrame)):
        return do_merge(left, right)
    if not is_data_lineage_tracked():
        return do_merge(*(side.drop(columns=lineage_names(side.columns)) for side in (left, right)))
    right_names = lineage_names(right.columns)
    if not (lineage_names(left.columns) and right_names):
        return do_merge(left, right)
    # Two frames that both carry lineage would leave the merge with both sides' columns suffixed
    merged = do_merge(left, right.rename(columns={c: c + _RIGHT for c in right_names}))
    left_held, right_held = read(merged), read(merged, _RIGHT)
    if left_held is None or right_held is None:
        fused = right_held if left_held is None else left_held
    else:
        fused = fuse(left_held, right_held)
    return write(merged.drop(columns=lineage_names(merged.columns)), fused)


def merge(left: pd.DataFrame, right: pd.DataFrame, **kwargs: typing.Any) -> pd.DataFrame:
    """`pd.merge(left, right, **kwargs)` with each field's lineage fused, the left side winning:
    the merge to call outside a function decorated with `Lineage`."""
    return fused_merge(left, right, lambda a, b: _PANDAS_MERGE(a, b, **kwargs))
