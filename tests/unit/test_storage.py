"""The two integer columns and the registry behind them."""

import concurrent.futures

import numpy as np
import pandas as pd
import pytest

import bloodline as bl
from bloodline import registry
from bloodline.layout import ROWS, SOURCE_MAP

P25 = bl.Source(source_type="DATA_SOURCE", source_metadata={"file_path": "products_2025.xlsx", "row_number": 0})
P26 = bl.Source(source_type="DATA_SOURCE", source_metadata={"file_path": "products_2026.csv", "row_number": 0})
SUP = bl.Source(source_type="DATA_SOURCE", source_metadata={"file_path": "suppliers.csv", "row_number": 0})
HEURISTIC = bl.Source(source_type="HEURISTIC")
RULE = bl.Source(source_type="RULE", source_metadata={"rule_id": "tshirt-mass-200g"})


def at_row(source: bl.Source, row: int) -> bl.Source:
    return source.with_metadata(row_number=row)


def lineage_of(table: pd.DataFrame) -> list[dict]:
    return [{field: bl.Source.from_dict(source) for field, source in row.items()} for row in bl.as_dicts(table)]


def columns(table: pd.DataFrame) -> tuple[list[int], list[int]]:
    """The source map ids, without their registry's tag, and the rows column."""
    return (table[SOURCE_MAP].to_numpy() & registry.ROW_MASK).tolist(), table[ROWS].tolist()


@pytest.fixture(autouse=True)
def _own_registry():
    with bl.scope():
        yield


def test_three_files_and_five_steps_hold_two_integers_per_row():
    # 1. load and stack
    p25 = pd.DataFrame({"sku": ["TSHIRT-01", "TSHIRT-02"], "mass": [180.0, 250.0]})
    p26 = pd.DataFrame({"sku": ["TSHIRT-03"], "mass": [-5.0]})
    products = pd.concat(
        [bl.stamp(p25, p25.columns, P25), bl.stamp(p26, p26.columns, P26)],
        ignore_index=True,
    )
    assert columns(products) == ([0, 0, 1], [1, 2, 1])

    # 2. merge the suppliers
    suppliers = pd.DataFrame({"sku": ["TSHIRT-01", "SHORT-01", "TSHIRT-02"], "factory": ["Porto", "Lodz", "Dhaka"]})
    products = bl.merge(products, bl.stamp(suppliers, suppliers.columns, SUP), on="sku", how="left")
    assert columns(products) == ([3, 3, 4], [-1, -2, 1])

    # 3. sanitize: an emptied cell loses its source
    products.loc[products["mass"] < 0, "mass"] = np.nan
    products = bl.apply_data_lineage(products, default_source=None)
    assert columns(products) == ([3, 3, 5], [-1, -2, 1])

    # 4. fill: the heuristic sources the cell it fills
    products["mass"] = products["mass"].fillna(160.0)
    products = bl.apply_data_lineage(products, default_source=HEURISTIC)
    assert columns(products) == ([3, 3, 6], [-1, -2, 1])

    # 5. a rule overrides one row's mass
    is_tshirt_02 = products["sku"] == "TSHIRT-02"
    products.loc[is_tshirt_02, "mass"] = 200.0
    products = bl.apply_data_lineage(
        products, default_source=RULE, row_mask=is_tshirt_02, column_names=["mass"], override=True
    )
    assert columns(products) == ([3, 7, 6], [-1, -2, 1])

    assert lineage_of(products) == [
        {"sku": at_row(P25, 0), "mass": at_row(P25, 0), "factory": at_row(SUP, 0)},
        {"sku": at_row(P25, 1), "mass": RULE, "factory": at_row(SUP, 2)},
        {"sku": at_row(P26, 0), "mass": HEURISTIC},
    ]
    assert len(registry.current().sources) == 6  # none, three files, the heuristic and the rule


def test_a_filter_a_sort_and_a_take_carry_each_rows_lineage():
    table = bl.stamp(pd.DataFrame({"value": [3, 1, 2]}), ["value"], P25)

    moved = table[table["value"] != 1].sort_values("value")

    assert bl.source_metadata(moved, "value", "row_number").tolist() == [2, 0]


def test_a_concat_over_two_field_sets_keeps_each_rows_own_fields():
    left = bl.stamp(pd.DataFrame({"sku": ["a"]}), ["sku"], P25)
    right = bl.stamp(pd.DataFrame({"mass": [1.0]}), ["mass"], P26)
    bare = pd.DataFrame({"sku": ["c"]})

    stacked = pd.concat([left, right, bare], ignore_index=True)

    assert lineage_of(stacked) == [{"sku": P25}, {"mass": P26}, {}]
    assert bl.tracked_fields(stacked) == ["sku", "mass"]


def test_a_side_by_side_concat_of_two_lineages_is_refused_rather_than_dropping_one():
    left = bl.stamp(pd.DataFrame({"sku": ["a"]}), ["sku"], P25)
    right = bl.stamp(pd.DataFrame({"mass": [1.0]}), ["mass"], P26)

    with pytest.raises(ValueError, match="two lineages"):
        bl.as_dicts(pd.concat([left, right], axis=1))


def test_a_merge_keeps_the_left_source_of_a_field_both_sides_hold():
    left = bl.stamp(pd.DataFrame({"sku": ["a", "b"], "mass": [1.0, 2.0]}), ["sku", "mass"], P25)
    right = bl.stamp(pd.DataFrame({"sku": ["b"], "factory": ["Porto"]}), ["sku", "factory"], SUP)

    merged = bl.merge(left, right, on="sku", how="outer")

    assert lineage_of(merged) == [
        {"sku": at_row(P25, 0), "mass": at_row(P25, 0)},
        {"sku": at_row(P25, 1), "mass": at_row(P25, 1), "factory": at_row(SUP, 0)},
    ]


def test_a_merge_keeps_each_sides_row_of_a_file_both_sides_read():
    table = bl.stamp(pd.DataFrame({"sku": ["a", "b"], "parent": ["b", None]}), ["sku", "parent"], P25)
    parents = table[["sku", *bl.lineage_column_names(table)]].rename(columns={"sku": "parent"})
    parents = bl.apply_data_lineage(parents, default_source=None, inheritance={"parent": "sku"})
    parents["parent_seen"] = True

    merged = bl.merge(table.drop(columns="parent"), parents, left_on="sku", right_on="parent", how="left")

    assert bl.source_metadata(merged, "sku", "row_number").tolist() == [0, 1]
    assert bl.field_source(merged.iloc[1], "parent") == at_row(P25, 1)


def test_two_files_sharing_a_row_number_keep_their_own_source():
    table = bl.with_lineage(pd.DataFrame({"a": [1], "b": [2]}), [{"a": at_row(P25, 3), "b": at_row(P26, 3)}])

    assert lineage_of(table) == [{"a": at_row(P25, 3), "b": at_row(P26, 3)}]


def test_a_negative_row_number_is_refused_rather_than_read_as_another_row():
    with pytest.raises(ValueError, match="row_number"):
        bl.stamp(pd.DataFrame({"a": [1]}), ["a"], at_row(P25, -1))


def test_set_sources_sets_the_masked_rows_by_position_only():
    table = bl.stamp(pd.DataFrame({"mass": [1.0, 2.0, 3.0]}, index=[10, 11, 12]), ["mass"], P25)

    updated = bl.set_sources(table, "mass", pd.Series([RULE, RULE, None]), pd.Series([False, True, True]))

    assert lineage_of(updated) == [{"mass": at_row(P25, 0)}, {"mass": RULE}, {}]


def test_the_dict_column_reads_back_without_the_registry_that_wrote_it():
    table = bl.stamp(pd.DataFrame({"sku": ["a", "b"]}), ["sku"], P25)
    printed = bl.with_dict_column(table)
    assert list(printed.columns) == ["sku", "data_lineage"]

    with bl.scope():
        restored = bl.from_dict_column(printed)
        assert lineage_of(restored) == [{"sku": at_row(P25, 0)}, {"sku": at_row(P25, 1)}]


def test_a_table_read_outside_the_scope_that_wrote_it_raises():
    with bl.scope():
        table = bl.stamp(pd.DataFrame({"sku": ["a"]}), ["sku"], P25)

    with pytest.raises(ValueError, match="another registry"):
        bl.as_dicts(table)


def test_editing_a_read_source_leaves_the_table_as_it_was():
    table = bl.stamp(pd.DataFrame({"sku": ["a"]}), ["sku"], RULE)

    read = bl.field_source(table.iloc[0], "sku")
    assert read is not None
    read.source_metadata["rule_id"] = "edited"

    assert bl.field_source(table.iloc[0], "sku") == RULE


def test_files_stamped_on_parallel_threads_keep_their_own_source():
    entries = registry.current()

    def load(i: int) -> pd.DataFrame:
        token = registry._CURRENT.set(entries)
        try:
            source = bl.Source(source_type="DATA_SOURCE", source_metadata={"file_path": f"{i}.csv", "row_number": 0})
            return bl.stamp(pd.DataFrame({"sku": [i] * 3}), ["sku"], source)
        finally:
            registry._CURRENT.reset(token)

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        stacked = pd.concat(list(pool.map(load, range(64))), ignore_index=True)

    assert bl.source_metadata(stacked, "sku", "file_path").tolist() == [f"{i}.csv" for i in stacked["sku"]]
    assert bl.source_metadata(stacked, "sku", "row_number").tolist() == [0, 1, 2] * 64
