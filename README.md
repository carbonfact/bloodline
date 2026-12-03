<h1>𝕭𝖑𝖔𝖔𝖉𝖑𝖎𝖓𝖊</h1>

<img src="https://media3.giphy.com/media/v1.Y2lkPTc5MGI3NjExc2VvOG54ZDR0d3lqaDE1dm8wMTR5dWZxbWViazZrYjUwdTFteW5tcSZlcD12MV9pbnRlcm5hbF9naWZfYnlfaWQmY3Q9Zw/26tn0L2jz3artlckM/giphy.gif" width="33%" align="right" />

<p>
<!-- Tests -->
<a href="https://github.com/carbonfact/bloodline/actions/workflows/test.yml">
    <img src="https://github.com/carbonfact/bloodline/actions/workflows/test.yml/badge.svg" alt="tests">
</a>

<!-- PyPI -->
<a href="https://pypi.org/project/bloodline">
    <img src="https://img.shields.io/pypi/v/bloodline.svg?label=release&color=blue" alt="pypi">
</a>

<!-- License -->
<a href="https://opensource.org/license/apache-2-0/">
    <img src="https://img.shields.io/github/license/carbonfact/bloodline" alt="license">
</a>
</p>

Bloodline is a small library to track *row-level* data lineage. It is not invasive and does not require modifying your code. Bloodline supports [pandas](https://pandas.pydata.org/), but could to be extended to other dataframe libraries.

We use Bloodline at [Carbonfact](https://www.carbonfact.com/) to manage data lineage across ETL pipelines which ingest our customers' heterogeneous data. This allows them to view where each data point we present to them comes from, as well as measuring data quality metrics.

- [Installation](#installation)
- [Getting started](#getting-started)
- [How it works](#how-it-works)
  - [How lineage is stored](#how-lineage-is-stored)
- [User guide](#user-guide)
  - [Reading lineage](#reading-lineage)
  - [n-ary return outputs](#n-ary-return-outputs)
  - [Using custom sources](#using-custom-sources)
  - [Inheriting lineage for derived columns](#inheriting-lineage-for-derived-columns)
  - [Manually updating lineage](#manually-updating-lineage)
  - [Writing lineage to a file](#writing-lineage-to-a-file)
  - [Scoping the registry](#scoping-the-registry)
  - [Generate entity relationship diagrams](#generate-entity-relationship-diagrams)
  - [Toggling tracking on/off](#toggling-tracking-onoff)
- [Upgrading from 0.x](#upgrading-from-0x)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)

## Installation

```sh
pip install bloodline
```

For local development:

```sh
git clone https://github.com/carbonfact/bloodline
cd bloodline && uv sync

# Check code quality
pre-commit install --hook-type pre-push
pre-commit run --all-files

# Run tests
uv run pytest
```

## Getting started

Bloodline provides a `Lineage` object, which you use as a decorator. Here’s a minimal example:

```py
>>> import bloodline as bl
>>> import pandas as pd

>>> lineage = bl.Lineage()

>>> @lineage
... def read_products():
...     return pd.read_csv('tests/examples/products.csv')

>>> products = read_products()

```

The dataframe `products` now holds its lineage in two integer columns, which Bloodline reads for you:

```
       sku  mass  price  data_lineage__source_map  data_lineage__rows
0  SKU-001   120     25                         0                   1
1  SKU-002   135     30                         0                   2
2  SKU-003    98     22                         0                   3
```

```py
>>> from pprint import pprint
>>> pprint(bl.as_dicts(products).iloc[1])
{'mass': {'source_metadata': {'file_path': 'tests/examples/products.csv',
                              'row_number': 1},
          'source_type': 'DATA_SOURCE'},
 'price': {'source_metadata': {'file_path': 'tests/examples/products.csv',
                               'row_number': 1},
           'source_type': 'DATA_SOURCE'},
 'sku': {'source_metadata': {'file_path': 'tests/examples/products.csv',
                             'row_number': 1},
         'source_type': 'DATA_SOURCE'}}

```

Each value is traced to its file and to its row in that file. What's nice is that you don't have to change anything about how you use pandas. You just need to decorate your data-processing functions with `@lineage`. Bloodline takes care of the rest.

Bloodline's default behavior is to impute a default source for new columns:

```py
>>> @lineage
... def calculate_mass_in_kg(products):
...     products["mass_kg"] = products["mass"] / 1000
...     return products

>>> products = calculate_mass_in_kg(products)
>>> bl.source_types(products, "mass_kg").tolist()
['UNKNOWN', 'UNKNOWN', 'UNKNOWN']

```

Bloodline automatically fuses lineage when you merge dataframes. When both sides hold a source for a column, as for the join key, the left side's is kept.

```py
>>> @lineage
... def read_purchases():
...     purchases = pd.read_csv("tests/examples/purchases.csv")
...     purchases = pd.merge(purchases, products, on="sku", how="left")
...     users = pd.read_csv("tests/examples/users.csv")
...     purchases = pd.merge(purchases, users, left_on="user_id", right_on="id", how="left")
...     return purchases

>>> purchases = read_purchases()
>>> for col, source in sorted(bl.as_dicts(purchases).iloc[2].items()):
...     metadata = source.get('source_metadata', {})
...     print(f"{col:<8} {source['source_type']:<12} {metadata.get('file_path', ''):<29} {metadata.get('row_number', '')}")
date     DATA_SOURCE  tests/examples/purchases.csv  2
id       DATA_SOURCE  tests/examples/users.csv      1
mass     DATA_SOURCE  tests/examples/products.csv   0
mass_kg  UNKNOWN
price    DATA_SOURCE  tests/examples/products.csv   0
sku      DATA_SOURCE  tests/examples/purchases.csv  2
user_id  DATA_SOURCE  tests/examples/purchases.csv  2

```

The third purchase reads row 2 of the purchases file, row 0 of the products file and row 1 of the users file.

## How it works

Here's what happens under the hood at a high level:

1. The `@lineage` decorator enters a context manager, which temporarily installs lineage-aware pandas hooks.
2. Reader functions like `pd.read_csv` source every value to the file it was read from, and to its row in that file.
3. Join methods like `pd.merge` and `DataFrame.join` fuse the lineage of both sides, preserving provenance across dataframes.
4. When the function returns, Bloodline's decorator imputes lineage for any new values using the decorator's default source, and removes the lineage of the values that were emptied.

What's crucial is that **data lineage is tracked at a row level**. If you concatenate two dataframes, each row in the resulting dataframe retains its own provenance. This differs from column-level lineage tracking, which can lose granularity when rows originate from different sources.

### How lineage is stored

Lineage answers one question per cell: where did this value come from? Most rows of a table share the same sources and differ only by their row number in the file. So Bloodline stores each distinct source once, in a **registry** held in memory, and gives every row only the parts that differ.

The registry holds three lists:

- `sources`: each source once, without its row number.
- `source_maps`: each distinct mapping of columns to sources.
- `row_maps`: for each distinct row read from two files or more, the row it reads in each file.

Every tracked table holds two `Int64` columns that point into the registry:

- `data_lineage__source_map`: a place in `source_maps`.
- `data_lineage__rows`: the file row the table's row comes from, plus one. 0 means no file row, as for a default source. A row read from two files or more holds a negative id into `row_maps`.

```mermaid
flowchart LR
    subgraph table["Table row"]
        sm["data_lineage__source_map"]
        rows["data_lineage__rows"]
    end
    sm --> maps["registry.source_maps<br/>column to source"]
    rows -- "n > 0: file row n - 1" --> source["Source with its row number"]
    rows -- "n < 0: row_maps[-n - 1]" --> rmaps["registry.row_maps<br/>one file row per file"]
    maps --> srcs["registry.sources<br/>file, heuristic, rule"]
    srcs --> source
    rmaps --> source
```

In the example above, the three rows of `products` share source map 0 (every column from `products.csv`) and hold file rows 1, 2 and 3, each plus one.

This is what makes lineage cheap to carry around:

- A filter, a sort, a take or a row-wise `pd.concat` moves two integers per row, whatever the number of columns. Plain pandas does it, with no hook.
- A merge works once per pair of left and right source maps that occurs, never once per cell.
- An update after a step works once per distinct combination of source map, row mask value and set of empty columns.
- The integers are only turned back into sources when something reads them, and each distinct source is decoded once.

`benchmarks/pipeline.py` runs a five-step pipeline you can use to measure this on your machine.

The advantages of Bloodline's design are:

- Users write normal pandas code. They don't have to swap `pd.merge` for a custom accessor.
- The `@lineage` decorator overrides pandas' methods temporarily, which avoids global side effects.
- Returning from the decorator triggers a final `apply_data_lineage` pass, ensuring each data point has lineage.

Here are the caveats:

- Not all pandas operations are necessarily covered, which can lead to missed lineage. A side-by-side `pd.concat(axis=1)` of two tracked dataframes leaves two lineages on one row, and the next read raises.
- The update groups rows by their set of empty columns. A table whose missing values differ on every row has as many groups as rows, and the update then costs as much as working row by row.
- The lineage columns only make sense next to the registry that wrote them, which lives in the Python process. To store lineage in a file, [write it as a dict column](#writing-lineage-to-a-file).
- `row_number` is the position of the row in the dataframe as pandas read it, starting at 0.

## User guide

### Reading lineage

The lineage columns are an implementation detail. These functions read them:

- `bl.as_dicts(df)` ~ one `{column: source}` dictionary per row.
- `bl.field_source(row, "mass")` ~ the `Source` of one column on one row.
- `bl.source_types(df, "mass")` ~ the source type of one column on each row.
- `bl.source_metadata(df, "mass", "file_path")` ~ one metadata key of one column on each row.
- `bl.source_type_counts(df)` ~ how many rows have a source of each type, per column.
- `bl.any_field_has_type(df, "HEURISTIC")` ~ per row, whether any column has a source of that type.
- `bl.map_sources(df, columns, func)` ~ `func` of each row's source, computed once per distinct source.
- `bl.has_lineage(df)`, `bl.tracked_fields(df)`, `bl.lineage_column_names(df)` and `bl.drop(df)` ~ tell the lineage columns apart from the data.

```py
>>> bl.field_source(products.iloc[2], "price")
Source(source_type='DATA_SOURCE', source_metadata={'file_path': 'tests/examples/products.csv', 'row_number': 2})

>>> pprint(bl.source_type_counts(products))
{('mass', 'DATA_SOURCE'): 3,
 ('mass_kg', 'UNKNOWN'): 3,
 ('price', 'DATA_SOURCE'): 3,
 ('sku', 'DATA_SOURCE'): 3}

```

### n-ary return outputs

The `@lineage` decorator assumes by default that the decorated function returns a single dataframe. This can be customized with the `return_arg` parameter:

```python
>>> @lineage(return_arg=0)
... def read_data():
...     return pd.DataFrame({'foo': [1, 2]}), 'bar'

>>> df, label = read_data()
>>> assert bl.has_lineage(df)

```

### Using custom sources

The default source can be overriden when instantiating the `Lineage` object:

```py
>>> lineage = bl.Lineage(
...     default_source=bl.Source(
...         source_type="CUSTOM_DEFAULT",
...         source_metadata={"reason": "default for new columns"}
...     )
... )

```

You can also specify custom sources when using the decorator:

```py
>>> @lineage.with_source(
...     source=bl.Source(
...         source_type="SNOWFLAKE"
...     )
... )
... def read_data_from_db():
...     df = pd.DataFrame({'price': [10, 15]})  # simulate reading from a database
...     return df

>>> df = read_data_from_db()
>>> pprint(bl.as_dicts(df).iloc[0])
{'price': {'source_type': 'SNOWFLAKE'}}

```

A source whose metadata holds a `row_number` is numbered row by row. `bl.stamp` sources the columns you name, the first row at the `row_number` given and each row after at the next one:

```py
>>> orders = pd.DataFrame({'order_id': [7, 8]})
>>> orders = bl.stamp(
...     orders,
...     ["order_id"],
...     bl.Source(source_type="SNOWFLAKE", source_metadata={"table": "orders", "row_number": 0}),
... )
>>> bl.source_metadata(orders, "order_id", "row_number").tolist()
[0, 1]

```

### Inheriting lineage for derived columns

When creating new columns derived from existing ones, you can instruct Bloodline to inherit lineage from parent columns:

```py
>>> @lineage(
...     inheritance={"discounted_price": "price"}
... )
... def add_discounted_price(df: pd.DataFrame) -> pd.DataFrame:
...     df["discounted_price"] = df["price"] * 0.9
...     df["foo"] = 42  # this column won't inherit lineage
...     return df

>>> df = add_discounted_price(df)
>>> pprint(bl.as_dicts(df).iloc[0])
{'discounted_price': {'source_type': 'SNOWFLAKE'},
 'foo': {'source_metadata': {'reason': 'default for new columns'},
         'source_type': 'CUSTOM_DEFAULT'},
 'price': {'source_type': 'SNOWFLAKE'}}

```

### Manually updating lineage

The `@lineage` decorator should cover most use cases, but sometimes you may need to manually adjust lineage information. This is where `bl.apply_data_lineage()` comes in handy. For example, you maybe want to update the lineage for a specific table subset after a bulk operation:

```py
>>> def clip_price(df: pd.DataFrame) -> pd.DataFrame:
...     threshold = 10
...     row_mask = df["price"] > threshold
...     df.loc[row_mask, "price"] = threshold
...     return bl.apply_data_lineage(
...         table=df,
...         default_source=bl.Source(
...             source_type="HEURISTIC",
...             source_metadata={"heuristic_name": "mass_filler"}
...         ),
...         row_mask=row_mask,
...         column_names=["price"],
...         override=True,
...     )

>>> df = clip_price(df)
>>> pprint(bl.as_dicts(df).iloc[1])
{'discounted_price': {'source_type': 'SNOWFLAKE'},
 'foo': {'source_metadata': {'reason': 'default for new columns'},
         'source_type': 'CUSTOM_DEFAULT'},
 'price': {'source_metadata': {'heuristic_name': 'mass_filler'},
           'source_type': 'HEURISTIC'}}

```

`apply_data_lineage` returns a new dataframe and leaves the lineage of the one it is given as it was, so keep what it returns.

Two more functions write lineage directly:

- `bl.set_sources(df, "price", sources, rows)` ~ set one column's source, row by row, on the rows selected.
- `bl.merge(left, right, **kwargs)` ~ `pd.merge` with the lineage of both sides fused, for use outside a decorated function.

### Writing lineage to a file

The two lineage columns point into a registry that lives in memory, so they mean nothing in a file. `bl.with_dict_column` replaces them with one `data_lineage` column of dictionaries, which you can write to Parquet or JSON. `bl.from_dict_column` reads it back:

```py
>>> printed = bl.with_dict_column(df)
>>> list(printed.columns)
['price', 'discounted_price', 'foo', 'data_lineage']

>>> restored = bl.from_dict_column(printed)
>>> bl.as_dicts(restored).equals(bl.as_dicts(df))
True

```

### Scoping the registry

By default every table of the process shares one registry, which grows with each new source and source map. A long-running process that runs many pipelines can give each its own registry, dropped on exit:

```py
>>> with bl.scope():
...     report = bl.source_type_counts(read_products())
>>> report
{('sku', 'DATA_SOURCE'): 3, ('mass', 'DATA_SOURCE'): 3, ('price', 'DATA_SOURCE'): 3}

```

A table written inside a scope cannot be read outside of it. Convert it with `bl.with_dict_column` before the scope exits if it has to outlive it.

### Generate entity relationship diagrams

Bloodline keeps track of each join between tables. You can generate E/R diagrams from the detected relationships. The relationship type is inferred from the unicity of the join keys.

```py
>>> import pandas as pd
>>> import bloodline as bl

>>> lineage = bl.Lineage(detect_relationships=True)

>>> @lineage
... def load_products():
...     return pd.read_csv("tests/examples/products.csv")

>>> @lineage
... def load_users():
...     return pd.read_csv("tests/examples/users.csv")

>>> @lineage
... def load_purchases():
...     purchases = pd.read_csv("tests/examples/purchases.csv")
...     users = load_users()
...     merged = pd.merge(left=purchases, right=users, left_on="user_id", right_on="id")
...     products = load_products()
...     merged = pd.merge(left=merged, right=products, on="sku")
...     return merged

>>> purchases = load_purchases()

>>> len(lineage.erd.relationships)
2

>>> with open("tests/examples/erd.mmd", "w") as f:
...     _ = f.write(lineage.erd.to_mermaid())

```

```mermaid
erDiagram
    "tests/examples/users.csv" ||--o{ "tests/examples/purchases.csv" : "id -> user_id"
    "tests/examples/products.csv" ||--o{ "tests/examples/purchases.csv" : "sku -> sku"
```

### Toggling tracking on/off

Bloodline exposes methods to control tracking at runtime:

- `bl.disable_data_lineage_tracking()` ~ disable tracking globally.
- `bl.enable_data_lineage_tracking()` ~ enable tracking globally.
- `bl.is_data_lineage_tracked()` ~ check if tracking is enabled.
- `bl.temporarily_disable_tracking()` ~ context manager to disable tracking temporarily.

## Upgrading from 0.x

Version 1.0 changes how lineage is stored, and with it how you read it:

- There is no `data_lineage` column of dictionaries anymore. Replace `df["data_lineage"]` with `bl.as_dicts(df)`, or with one of the [reading functions](#reading-lineage). To get the column back, for a file, call `bl.with_dict_column(df)`.
- `apply_data_lineage` and the decorated functions return a new dataframe with the lineage, and no longer write it into the dataframe they are given. Keep what they return.
- `pd.read_csv` and `pd.read_excel` now record a `row_number` in `source_metadata`, and `read_excel` its `sheet_name`.
- In a merge, a column both sides hold a source for keeps the left side's source. It used to take the right side's.
- A table with no source at all holds no lineage column.

## Roadmap

- Bring more pandas operations under the hook manager -- e.g. `DataFrame.fillna`, `DataFrame.where`, `DataFrame.assign`, `pd.melt`, `DataFrame.loc`, `DataFrame.rename`
- Flesh out the developer guide with real-world recipes as new hooks land
- Experiment with lightweight lineage visualizations once the API surface settles
- Allow tracking the whole lifecycle of each data point, not just its source
- Support other dataframe libraries like [Polars](https://www.pola.rs/)
- Write the lineage struct to Parquet straight from the integer columns, without building the dictionaries

## Contributing

Feel free to reach out to [alexis@carbonfact.com](mailto:alexis@carbonfact.com) and [max@carbonfact.com](mailto:max@carbonfact.com) if you want to know more and/or contribute 😊

## License

Bloodline is free and open-source software licensed under the Apache License, Version 2.0.
