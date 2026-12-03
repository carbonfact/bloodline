"""Time and peak memory of a five-step pipeline: load and stack two files, merge a third, empty
some cells, fill them with a heuristic, override some rows with a rule.

    uv run python benchmarks/pipeline.py --rows 200000 --columns 20

Runs on any version of bloodline, so two checkouts can be compared. `--print` also builds one
dictionary per row at the end, which versions before 1.0 hold at every step.
"""

import argparse
import importlib.metadata
import resource
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd

import bloodline as bl


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=200_000)
    parser.add_argument("--columns", type=int, default=20)
    parser.add_argument("--print", action="store_true", dest="printed")
    args = parser.parse_args()

    rng = np.random.default_rng(0)
    folder = Path(tempfile.mkdtemp())
    half = args.rows // 2
    for name in ("products_2025.csv", "products_2026.csv"):
        table = pd.DataFrame({f"field_{k}": rng.random(half) for k in range(args.columns)})
        table.insert(0, "sku", [f"{name}-{i}" for i in range(half)])
        table["mass"] = np.where(rng.random(half) < 0.1, -5.0, 180.0)
        table.to_csv(folder / name, index=False)
    skus = [f"products_2025.csv-{i}" for i in range(half)]
    pd.DataFrame({"sku": skus, "factory": "Porto"}).to_csv(folder / "suppliers.csv", index=False)

    lineage = bl.Lineage()

    @lineage
    def load() -> pd.DataFrame:
        products = pd.concat(
            [pd.read_csv(folder / "products_2025.csv"), pd.read_csv(folder / "products_2026.csv")],
            ignore_index=True,
        )
        return pd.merge(products, pd.read_csv(folder / "suppliers.csv"), on="sku", how="left")

    @lineage
    def sanitize(products: pd.DataFrame) -> pd.DataFrame:
        products.loc[products["mass"] < 0, "mass"] = np.nan
        return products

    @lineage.with_source(source="HEURISTIC", metadata={"heuristic_name": "mass_filler"})
    def fill(products: pd.DataFrame) -> pd.DataFrame:
        products["mass"] = products["mass"].fillna(160.0)
        return products

    def rule(products: pd.DataFrame) -> pd.DataFrame:
        row_mask = products["sku"].str.endswith("7")
        products.loc[row_mask, "mass"] = 200.0
        return bl.apply_data_lineage(
            products,
            default_source=bl.Source(source_type="RULE", source_metadata={"rule_id": "mass-200g"}),
            row_mask=row_mask,
            column_names=["mass"],
            override=True,
        )

    start = time.perf_counter()
    products = rule(fill(sanitize(load())))
    if args.printed and hasattr(bl, "as_dicts"):
        bl.as_dicts(products)
    seconds = time.perf_counter() - start
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)
    print(f"bloodline {importlib.metadata.version('bloodline')} rows={len(products)}")
    print(f"seconds={seconds:.2f} peak_rss_mb={peak:.0f}")


if __name__ == "__main__":
    main()
