import logging

import pandas as pd

import bloodline as bl


def test_lineage_gives_every_value_the_default_source():
    lineage = bl.Lineage()

    @lineage
    def build_df():
        return pd.DataFrame({"value": [1, 2]})

    result = build_df()
    assert bl.has_lineage(result)
    assert bl.source_types(result, "value").tolist() == ["UNKNOWN", "UNKNOWN"]


def test_with_source_allows_custom_type():
    lineage = bl.Lineage()
    heuristic = lineage.with_source(source="HEURISTIC", metadata={"heuristic_name": "mass_filler"})

    @heuristic
    def fill(df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df["mass"] = 2
        return df

    result = fill(pd.DataFrame({"mass": [0]}))
    assert bl.field_source(result.iloc[0], "mass") == bl.Source(
        source_type="HEURISTIC", source_metadata={"heuristic_name": "mass_filler"}
    )


def test_non_dataframe_result_emits_warning(caplog):
    lineage = bl.Lineage()

    @lineage
    def invalid():
        return "oops"

    with caplog.at_level(logging.WARNING):
        assert invalid() == "oops"

    assert any("Lineage decorator expected" in record.message for record in caplog.records)


def test_tuple_return():
    lineage = bl.Lineage()

    @lineage(return_arg=0)
    def build_df():
        return pd.DataFrame({"value": [1, 2]}), "foo"

    table, _ = build_df()
    assert bl.source_types(table, "value").tolist() == ["UNKNOWN", "UNKNOWN"]


def test_dict_return():
    lineage = bl.Lineage()

    @lineage(return_arg="table")
    def build_df():
        return {"table": pd.DataFrame({"value": [1, 2]}), "foo": "bar"}

    table = build_df()["table"]
    assert bl.source_types(table, "value").tolist() == ["UNKNOWN", "UNKNOWN"]


def test_tuple_return_with_source():
    lineage = bl.Lineage()
    heuristic = lineage.with_source(source="HEURISTIC", metadata={"heuristic_name": "mass_filler"})

    @heuristic(return_arg=0)
    def fill(df: pd.DataFrame) -> tuple[pd.DataFrame, str]:
        df = df.copy()
        df["mass"] = 2
        return df, "foo"

    table, _ = fill(pd.DataFrame({"mass": [0]}))
    assert bl.source_types(table, "mass").tolist() == ["HEURISTIC"]
    assert bl.source_metadata(table, "mass", "heuristic_name").tolist() == ["mass_filler"]
