"""Row-level data lineage for dataframes: where each value of a table came from.

`source` says what a source is, `registry` holds the sources and source maps tables share,
`layout` the two integer columns a table holds them in and the form the operations work on,
`reading` every read, `writing` the writes that give rows a lineage, `apply` the update after a
step, `merging` the fuse across a merge, `printing` the dict form, and `lineage` the decorator
that runs them around a function.
"""

from .apply import apply_data_lineage
from .lineage import Lineage
from .merging import merge
from .printing import as_dicts, from_dict_column, with_dict_column
from .reading import (
    any_field_has_type,
    drop,
    field_source,
    has_lineage,
    is_lineage_column,
    lineage_column_names,
    map_sources,
    source_metadata,
    source_type_counts,
    source_types,
    tracked_fields,
)
from .registry import scope
from .source import Source, SourceType
from .tracking import (
    disable_data_lineage_tracking,
    enable_data_lineage_tracking,
    is_data_lineage_tracked,
    temporarily_disable_tracking,
)
from .writing import set_sources, stamp, with_lineage

__all__ = [
    "Lineage",
    "Source",
    "SourceType",
    "any_field_has_type",
    "apply_data_lineage",
    "as_dicts",
    "disable_data_lineage_tracking",
    "drop",
    "enable_data_lineage_tracking",
    "field_source",
    "from_dict_column",
    "has_lineage",
    "is_data_lineage_tracked",
    "is_lineage_column",
    "lineage_column_names",
    "map_sources",
    "merge",
    "scope",
    "set_sources",
    "source_metadata",
    "source_type_counts",
    "source_types",
    "stamp",
    "temporarily_disable_tracking",
    "tracked_fields",
    "with_dict_column",
    "with_lineage",
]
