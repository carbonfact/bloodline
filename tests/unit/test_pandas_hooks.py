import pandas as pd

import bloodline as bl
from bloodline.pandas_hooks import PandasHookManager, pandas_lineage_patched

FILE = bl.Source(source_type="DATA_SOURCE", source_metadata={"file_path": "left.csv", "row_number": 0})
HARD = bl.Source(source_type="HARD_CODED")


def test_read_csv_sources_each_row_to_its_row_of_the_file(tmp_path):
    csv_path = tmp_path / "data.csv"
    csv_path.write_text("id,value\n1,10\n2,\n", encoding="utf-8")

    with pandas_lineage_patched(None):
        df = pd.read_csv(csv_path)

    assert bl.as_dicts(df).tolist() == [
        {
            "id": {"source_type": "DATA_SOURCE", "source_metadata": {"file_path": str(csv_path), "row_number": 0}},
            "value": {"source_type": "DATA_SOURCE", "source_metadata": {"file_path": str(csv_path), "row_number": 0}},
        },
        {"id": {"source_type": "DATA_SOURCE", "source_metadata": {"file_path": str(csv_path), "row_number": 1}}},
    ]


def test_read_csv_reads_the_path_given_by_keyword(tmp_path):
    csv_path = tmp_path / "data.csv"
    csv_path.write_text("id\n1\n", encoding="utf-8")

    with pandas_lineage_patched(None):
        df = pd.read_csv(filepath_or_buffer=csv_path)

    assert bl.source_metadata(df, "id", "file_path").tolist() == [str(csv_path)]


def test_pandas_is_restored_on_exit():
    read_csv, merge, join = pd.read_csv, pd.merge, pd.DataFrame.join

    with pandas_lineage_patched(None):
        assert pd.merge is not merge

    assert (pd.read_csv, pd.merge, pd.DataFrame.join) == (read_csv, merge, join)


def test_merge_fuses_both_lineages_into_one():
    left = bl.with_lineage(pd.DataFrame({"id": [1], "value": [10]}), [{"id": FILE, "value": FILE}])
    right = bl.with_lineage(pd.DataFrame({"id": [1], "extra": [99]}), [{"extra": HARD}])

    with pandas_lineage_patched(None):
        merged = pd.merge(left, right, on="id")
        by_method = left.merge(right, on="id")

    assert set(merged.columns) == {"id", "value", "extra", *bl.lineage_column_names(left)}
    assert bl.field_source(merged.iloc[0], "extra") == HARD
    assert bl.field_source(merged.iloc[0], "value") == FILE
    pd.testing.assert_frame_equal(merged, by_method)


def test_join_with_a_series_keeps_the_frame_lineage():
    left = bl.with_lineage(pd.DataFrame({"value": [10]}), [{"value": FILE}])

    with pandas_lineage_patched(None):
        joined = left.join(pd.Series([1], name="extra"))

    assert bl.field_source(joined.iloc[0], "value") == FILE
    assert bl.source_types(joined, "extra").tolist() == ["UNKNOWN"]


def test_each_sheet_of_a_workbook_is_sourced_to_its_own_sheet_and_rows():
    sheets = {"2025": pd.DataFrame({"sku": ["a", "b"]}), "2026": pd.DataFrame({"sku": ["c"]})}

    tagged = PandasHookManager._tag_data_source(sheets, ("products.xlsx",), {"sheet_name": None})

    assert bl.field_source(tagged["2025"].iloc[1], "sku") == bl.Source(
        source_type="DATA_SOURCE",
        source_metadata={"file_path": "products.xlsx", "sheet_name": "2025", "row_number": 1},
    )
    assert bl.source_metadata(tagged["2026"], "sku", "sheet_name").tolist() == ["2026"]
