"""Compare the finished database with the original files, cell by cell.

The original files are read again here. The adapters are not used.
"""
from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd
from openpyxl.utils import get_column_letter

from drconcrete.harmonization.mappings import grids, load_all

NOT_VALUES = {"-", "–", "—", "/", "`", "na", "n/a"}


def cells(cfg: dict, data: dict) -> pd.DataFrame:
    """Every filled data cell of the mapped tables and composition blocks, with its expected unit factor."""
    out = []
    for sid, mapping in cfg["maps"].items():
        for table in mapping["tables"]:
            rules = {c["column"]: c for c in table["columns"]}
            for i, row in enumerate(data[sid, table["file"]][table["sheet"]][table["header_rows"]:], table["header_rows"] + 1):
                for j, raw in enumerate(row, 1):
                    if raw is not None and str(raw).strip():
                        c = rules[get_column_letter(j)]
                        out.append((sid, table["file"], table["sheet"], i, c["column"], raw, c["to"], c.get("unit"),
                                    c.get("property"), "property_from" in c))
        for block in mapping.get("composition", {}).get("blocks", []):
            file = mapping["composition"]["file"]
            rows = data[sid, file][block["sheet"]]
            labels = mapping["composition"]["row_labels"]
            first = [get_column_letter(k + 1) for k in range(300)].index(block["property_column"])
            for i in range(block["first_row"], block["last_row"] + 1):
                rule = labels[" ".join(str(rows[i - 1][first]).split())]
                for j, raw in enumerate(rows[i - 1][first + 1:], first + 2):
                    if raw is not None and str(raw).strip():
                        out.append((sid, file, block["sheet"], i, get_column_letter(j), raw, "measurements", rule["unit"], rule["property"], False))
    return pd.DataFrame(out, columns=["source_id", "file", "sheet", "row", "column", "raw", "to", "unit", "property", "flexible"])


def compare(root: Path, database: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return a summary per source and the list of differences."""
    cfg = load_all(root)
    original = cells(cfg, grids(root, cfg))
    con = duckdb.connect(str(database), read_only=True)
    stored = con.execute("""
        SELECT v.source_id, regexp_extract(f.path, '[^/]+$') AS file, p.sheet, p.source_row AS row, p.source_column AS "column",
               p.original_value, p.target_table, p.target_field, coalesce(m.value, c.quantity) AS value,
               coalesce(m.value_text, m.missing_code, c.missing_code) AS instead, m.property_id, m.uncertainty, m.age_days, m.limit_sign
        FROM provenance p JOIN source_files f ON f.file_id = p.file_id JOIN source_versions v ON v.source_version_id = f.source_version_id
        LEFT JOIN measurements m ON m.measurement_id = CASE WHEN p.target_table = 'measurements' THEN p.target_id END
        LEFT JOIN mix_components c ON c.component_id = CASE WHEN p.target_table = 'mix_components' THEN p.target_id END
        WHERE p.original_value IS NOT NULL""").df()
    con.close()
    key = ["source_id", "file", "sheet", "row", "column"]
    merged = original.merge(stored, on=key, how="left", indicator=True)
    factor = merged["unit"].map(lambda u: cfg["units"].get(u, {}).get("factor", 1.0))
    number = pd.to_numeric(merged["raw"].map(lambda x: str(x).replace("\u2009", "").strip().lstrip("<>≤≥ ")), errors="coerce")
    is_value = merged["target_field"].isin(["value", "quantity"]) & merged["target_table"].isin(["measurements", "mix_components"])
    problem = pd.Series("", index=merged.index)
    problem[merged["_merge"] == "left_only"] = "cell not in the database"
    found = merged["_merge"] == "both"
    problem[found & (merged["raw"].astype(str) != merged["original_value"].astype(str))] = "original value differs"
    expected = number * factor
    same = (merged["value"] - expected).abs() <= 1e-9 * expected.abs().clip(lower=1)
    explained = merged["instead"].notna() & merged["value"].isna()
    problem[found & is_value & number.notna() & ~same & ~explained] = "stored value differs"
    problem[found & is_value & number.isna() & ~explained] = "text without explanation"
    wrong = merged["property_id"].notna() & merged["property"].notna() & ~merged["flexible"].astype(bool) & (merged["property_id"] != merged["property"])
    problem[found & is_value & wrong] = "wrong property"
    merged["problem"] = problem
    summary = merged.assign(numeric=is_value & number.notna() & same).groupby("source_id").agg(
        links=("row", "size"), numeric_values_equal=("numeric", "sum"), problems=("problem", lambda s: int((s != "").sum())))
    summary.insert(0, "filled_cells", original.groupby("source_id").size())
    zero = merged[is_value & explained & number.notna()]
    summary["numbers_set_to_missing"] = zero.groupby("source_id").size()
    return summary.fillna(0).astype(int).reset_index(), merged[merged["problem"] != ""]
