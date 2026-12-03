"""Random pipelines, checked against lineage held the plain way: one `{field: source}` dict per row."""

import numpy as np
import pandas as pd
import pytest

import bloodline as bl
from bloodline.apply import empty_cells

REF = "ref"
SOURCES = [
    bl.Source(source_type="HEURISTIC", source_metadata={"name": "filler"}),
    bl.Source(source_type="RULE", source_metadata={"rule_id": "R1"}),
    bl.Source(source_type="UNKNOWN"),
    None,
]


def loaded(rng: np.random.Generator, name: str, columns: list[str], n: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """A file as bloodline holds it once read, and as the reference does."""
    data = pd.DataFrame({c: rng.integers(0, 4, n).astype(float) for c in columns})
    data["key"] = rng.integers(0, 6, n)
    data = data.mask(rng.random(data.shape) < 0.2)
    source = bl.Source(source_type="DATA_SOURCE", source_metadata={"file_path": name, "row_number": 0})
    held = bl.apply_data_lineage(bl.stamp(data, data.columns, source), default_source=None)
    reference = data.copy()
    reference[REF] = [
        {c: source.with_metadata(row_number=i) for c in data.columns if not pd.isna(data[c].iloc[i])} for i in range(n)
    ]
    return held, reference


def reference_apply(table, default_source, inheritance, row_mask, column_names, override):
    """The update, one row and one field at a time."""
    selected = table.index.isin(table.loc[row_mask].index) if row_mask is not None else np.ones(len(table), bool)
    fields = [c for c in table.columns if c != REF and (column_names is None or c in column_names)]
    empty = {c: empty_cells(table[c]) for c in table.columns if c != REF}
    updated = []
    for i, held in enumerate(table[REF]):
        held = dict(held) if isinstance(held, dict) else {}
        if selected[i]:
            before = dict(held)
            for field in fields:
                if empty[field][i] or (field in before and not override):
                    continue
                parent = None if override else inheritance.get(field)
                if parent in before:
                    held[field] = before[parent]
                elif default_source is not None:
                    held[field] = default_source
            held = {f: s for f, s in held.items() if f in empty and not empty[f][i]}
        updated.append(held)
    return table.assign(**{REF: updated})


def reference_merge(left, right, **kwargs):
    merged = pd.merge(left, right.rename(columns={REF: "ref_right"}), **kwargs)
    merged[REF] = [
        {**(theirs if isinstance(theirs, dict) else {}), **(ours if isinstance(ours, dict) else {})}
        for ours, theirs in zip(merged[REF], merged.pop("ref_right"), strict=True)
    ]
    return merged


def assert_same(held: pd.DataFrame, reference: pd.DataFrame) -> None:
    pd.testing.assert_frame_equal(bl.drop(held), reference.drop(columns=REF))
    ours = [{f: bl.Source.from_dict(s) for f, s in row.items()} for row in bl.as_dicts(held)]
    assert ours == [row if isinstance(row, dict) else {} for row in reference[REF]]


@pytest.mark.parametrize("seed", range(40))
def test_a_random_pipeline_reads_as_the_dicts_do(seed):
    rng = np.random.default_rng(seed)
    with bl.scope():
        first, first_ref = loaded(rng, "a.csv", ["mass", "price"], 12)
        second, second_ref = loaded(rng, "b.csv", ["mass", "color"], 9)
        held = pd.concat([first, second], ignore_index=True)
        reference = pd.concat([first_ref, second_ref], ignore_index=True)
        assert_same(held, reference)

        for step in range(8):
            action = rng.choice(["merge", "self merge", "take", "empty", "fill", "derive"])
            if action == "merge":
                how = str(rng.choice(["left", "inner", "outer"]))
                other, other_ref = loaded(rng, f"c{step}.csv", [f"extra_{step}"], 5)
                held = bl.merge(held, other, on="key", how=how)
                reference = reference_merge(reference, other_ref, on="key", how=how)
            elif action == "self merge":
                # the same file read at two rows of one merged row
                names = {"key": "key_right", "mass": f"mass_{step}"}
                held = bl.merge(
                    held,
                    held[["key", "mass", *bl.lineage_column_names(held)]].rename(columns=names),
                    left_on="key",
                    right_on="key_right",
                    how="left",
                ).drop(columns="key_right")
                reference = reference_merge(
                    reference,
                    reference[["key", "mass", REF]].rename(columns=names),
                    left_on="key",
                    right_on="key_right",
                    how="left",
                ).drop(columns="key_right")
                # the right side's entries are still named after its own columns: the update drops them
                held = bl.apply_data_lineage(held, default_source=None, inheritance={f"mass_{step}": "mass"})
                reference = reference_apply(reference, None, {f"mass_{step}": "mass"}, None, None, False)
            elif action == "take":
                order = rng.permutation(len(held))[: max(1, int(len(held) * 0.8))]
                held, reference = held.iloc[order], reference.iloc[order]
                if rng.random() < 0.5:
                    held, reference = held.reset_index(drop=True), reference.reset_index(drop=True)
            else:
                column = str(rng.choice([c for c in reference.columns if c not in (REF, "key")]))
                mask = pd.Series(rng.random(len(held)) < 0.4, index=held.index)
                if action == "empty":
                    held, reference = held.copy(), reference.copy()
                    held.loc[mask, column] = np.nan
                    reference.loc[mask, column] = np.nan
                    arguments = (None, {}, None, None, False)
                elif action == "fill":
                    held, reference = held.copy(), reference.copy()
                    held.loc[mask, column] = 99.0
                    reference.loc[mask, column] = 99.0
                    override = bool(rng.random() < 0.5)
                    arguments = (SOURCES[rng.integers(len(SOURCES))], {}, mask, [column], override)
                else:
                    held = held.assign(**{f"derived_{step}": held[column] * 2})
                    reference = reference.assign(**{f"derived_{step}": reference[column] * 2})
                    reference = reference[[c for c in reference.columns if c != REF] + [REF]]
                    arguments = (SOURCES[rng.integers(3)], {f"derived_{step}": column}, None, None, False)
                default, inheritance, row_mask, column_names, override = arguments
                held = bl.apply_data_lineage(
                    held,
                    default_source=default,
                    inheritance=inheritance,
                    row_mask=row_mask,
                    column_names=column_names,
                    override=override,
                )
                reference = reference_apply(reference, default, inheritance, row_mask, column_names, override)
            # a merge on a key that repeats multiplies the rows
            held, reference = held.head(60), reference.head(60)
            assert_same(held, reference)
