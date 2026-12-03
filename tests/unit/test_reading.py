import pandas as pd

import bloodline as bl

FILE = bl.Source(source_type="DATA_SOURCE", source_metadata={"file_path": "orders.csv", "row_number": 3})
RULE = bl.Source(source_type="RULE", source_metadata={"rule_id": "R1", "tags": ["a", "b"]})


def table_of(*lineages: dict) -> pd.DataFrame:
    return bl.with_lineage(pd.DataFrame({"mass": range(len(lineages))}), lineages)


def test_source_types_and_metadata_read_none_where_the_row_has_no_source():
    table = table_of({"mass": FILE}, {"mass": RULE}, {"color": RULE}, {})

    assert bl.source_types(table, "mass").tolist() == ["DATA_SOURCE", "RULE", None, None]
    assert bl.source_metadata(table, "mass", "file_path").tolist() == ["orders.csv", None, None, None]
    assert bl.source_metadata(table, "mass", "row_number").tolist() == [3, None, None, None]
    assert bl.source_metadata(table, "mass", "tags").tolist() == [None, ["a", "b"], None, None]
    assert bl.source_types(table, "unknown field").tolist() == [None] * 4


def test_map_sources_runs_once_per_distinct_source_of_the_fields_asked():
    table = table_of({"mass": FILE, "color": RULE, "size": RULE}, {"mass": FILE}, {})
    seen = []

    def name(source: bl.Source | None) -> str:
        seen.append(source)
        return "none" if source is None else str(source.source_type)

    mapped = bl.map_sources(table, {"mass", "color"}, name)

    assert {field: values.tolist() for field, values in mapped.items()} == {
        "mass": ["DATA_SOURCE", "DATA_SOURCE", None],
        "color": ["RULE", None, None],
    }
    assert seen == [FILE, RULE]


def test_any_field_has_type_and_source_type_counts():
    table = table_of({"mass": FILE, "color": RULE}, {"mass": FILE}, {"mass": RULE}, {})

    assert bl.any_field_has_type(table, "RULE").tolist() == [True, False, True, False]
    assert bl.any_field_has_type(table, bl.SourceType.DATA_SOURCE).tolist() == [True, True, False, False]
    assert bl.source_type_counts(table) == {
        ("mass", "DATA_SOURCE"): 2,
        ("mass", "RULE"): 1,
        ("color", "RULE"): 1,
    }


def test_field_source_reads_a_row_with_or_without_lineage():
    row = table_of({"mass": FILE}).iloc[0]

    assert bl.field_source(row, "mass") == FILE
    assert bl.field_source(row, "color") is None
    assert bl.field_source(pd.Series({"mass": 1.0}), "mass") is None


def test_the_lineage_columns_are_told_apart_from_the_data():
    table = table_of({"mass": FILE})

    assert bl.has_lineage(table) and not bl.has_lineage(bl.drop(table))
    assert list(bl.drop(table).columns) == ["mass"]
    assert bl.tracked_fields(table) == ["mass"]
    assert bl.is_lineage_column("data_lineage") and not bl.is_lineage_column("mass")
