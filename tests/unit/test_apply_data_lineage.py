import numpy as np
import pandas as pd
import pytest

import bloodline as bl

FILE = bl.Source(source_type="DATA_SOURCE", source_metadata={"file_path": "orders.csv", "row_number": 3})
RULE = bl.Source(source_type="RULE", source_metadata={"rule_id": "R1"})
DEFAULT = bl.Source(source_type="UNKNOWN", source_metadata={"origin": "test"})

FILLED_THEN_EMPTY = {
    "float NaN": pd.Series([1.0, np.nan]),
    "Float64 NA": pd.Series([1.0, None], dtype="Float64"),
    "Float64 NaN its mask misses": pd.Series([1.0, 0.0], dtype="Float64") / pd.Series([1.0, 0.0], dtype="Float64"),
    "Int64 NA": pd.Series([1, None], dtype="Int64"),
    "string NA": pd.Series(["a", None], dtype="string"),
    "object None": pd.Series(["a", None], dtype=object),
    "an empty string is filled": pd.Series(["", None], dtype=object),
    "boolean NA": pd.Series([False, None], dtype="boolean"),
    "datetime NaT": pd.Series([pd.Timestamp("2026-01-01"), pd.NaT]),
    "category NaN": pd.Series(["a", None], dtype="category"),
    "empty set": pd.Series([{"KNITTING"}, set()]),
    "empty list": pd.Series([["a"], []]),
    "empty tuple": pd.Series([("a",), ()]),
}


def lineage_of(table: pd.DataFrame) -> list[dict]:
    return [{field: bl.Source.from_dict(source) for field, source in row.items()} for row in bl.as_dicts(table)]


def test_the_default_is_set_only_where_a_filled_field_has_no_source():
    table = bl.with_lineage(pd.DataFrame({"id": [1, 2], "value": [None, 42]}), [{"id": FILE}, {}])

    updated = bl.apply_data_lineage(table, default_source=DEFAULT)

    assert lineage_of(updated) == [{"id": FILE}, {"id": DEFAULT, "value": DEFAULT}]


def test_a_default_given_as_a_dict_reads_as_its_source():
    updated = bl.apply_data_lineage(pd.DataFrame({"value": [1]}), default_source=DEFAULT.to_dict())

    assert lineage_of(updated) == [{"value": DEFAULT}]


@pytest.mark.parametrize("values", FILLED_THEN_EMPTY.values(), ids=FILLED_THEN_EMPTY.keys())
def test_an_empty_cell_gets_no_source_and_loses_the_one_it_had(values):
    table = bl.with_lineage(pd.DataFrame({"value": values}), [{"value": FILE}, {"value": FILE}])

    assert lineage_of(bl.apply_data_lineage(table, default_source=DEFAULT)) == [{"value": FILE}, {}]
    assert lineage_of(bl.apply_data_lineage(bl.drop(table), default_source=DEFAULT)) == [{"value": DEFAULT}, {}]


def test_a_child_field_inherits_its_parent_source_before_the_default():
    table = bl.with_lineage(pd.DataFrame({"parent": [10, 20], "child": [11, 21]}), [{"parent": FILE}, {}])

    updated = bl.apply_data_lineage(table, default_source=DEFAULT, inheritance={"child": "parent"})

    assert lineage_of(updated) == [{"parent": FILE, "child": FILE}, {"parent": DEFAULT, "child": DEFAULT}]


def test_override_replaces_the_source_on_the_masked_rows_and_named_columns_only():
    table = bl.with_lineage(
        pd.DataFrame({"value": [100, 200], "other": [1, 2]}, index=["a", "b"]),
        [{"value": FILE, "other": FILE}, {"value": FILE, "other": FILE}],
    )

    updated = bl.apply_data_lineage(
        table, default_source=RULE, row_mask=table["value"] > 150, column_names=["value"], override=True
    )

    assert lineage_of(updated) == [{"value": FILE, "other": FILE}, {"value": RULE, "other": FILE}]


def test_an_entry_for_a_column_the_table_lacks_is_dropped():
    table = bl.with_lineage(pd.DataFrame({"value": [1]}), [{"value": FILE, "gone": FILE}])

    assert lineage_of(bl.apply_data_lineage(table, default_source=None)) == [{"value": FILE}]


def test_the_table_given_is_left_as_it_was():
    table = bl.with_lineage(pd.DataFrame({"value": [1]}), [{"value": FILE}])
    before = table.copy()

    bl.apply_data_lineage(table, default_source=RULE, override=True)

    pd.testing.assert_frame_equal(table, before)


def test_disabled_tracking_writes_no_lineage_and_drops_the_one_held():
    table = bl.with_lineage(pd.DataFrame({"value": [1]}), [{"value": FILE}])

    with bl.temporarily_disable_tracking():
        updated = bl.apply_data_lineage(table, default_source=DEFAULT)

    assert not bl.has_lineage(updated)
    assert list(updated.columns) == ["value"]
