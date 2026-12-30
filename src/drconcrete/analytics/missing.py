"""Measure missing information in the source tables, without filling anything."""
from __future__ import annotations

import pandas as pd
from openpyxl.utils import column_index_from_string, get_column_letter

from drconcrete.analytics.profile import join_headers
from drconcrete.ingestion.builder import MISSING_TEXT


def table_frame(rows: list[list], header_rows: int) -> tuple[pd.DataFrame, dict[str, str]]:
    names = join_headers(rows[:header_rows])
    width = len(names)
    body = [list(r) + [None] * (width - len(r)) for r in rows[header_rows:] if any(c is not None and str(c).strip() for c in r)]
    frame = pd.DataFrame(body, columns=[get_column_letter(i + 1) for i in range(width)], dtype=object)
    empty = frame.map(lambda x: x is None or str(x).strip().lower() in MISSING_TEXT)
    return frame.mask(empty), {get_column_letter(i + 1): n for i, n in enumerate(names)}


def relevant_rows(frame: pd.DataFrame, rule: dict, rules: dict[str, dict]) -> tuple[pd.Series, str]:
    """A fiber length can only be missing when the mixture has that fiber, and so on."""
    parent = rules.get(str(rule.get("of")))
    everything = pd.Series(True, index=frame.index)
    if parent and parent["to"] == "mix_components":
        return pd.to_numeric(frame[parent["column"]], errors="coerce").fillna(0) > 0, f"rows using column {parent['column']}"
    if rule["to"] == "test_methods.standard" or rule["to"] == "specimens":
        columns = []
        for part in str(rule["of"]).split(","):
            a, _, z = part.strip().partition(":")
            first, last = column_index_from_string(a), column_index_from_string(z or a)
            columns += [get_column_letter(i) for i in range(first, last + 1)]
        return frame[columns].notna().any(axis=1), "rows with a result"
    return everything, "all rows"


def missing_by_column(cfg: dict, data: dict) -> pd.DataFrame:
    out = []
    for sid, mapping in cfg["maps"].items():
        for table in mapping["tables"]:
            frame, names = table_frame(data[sid, table["file"]][table["sheet"]], table["header_rows"])
            rules = {c["column"]: c for c in table["columns"]}
            for c in table["columns"]:
                if "fill" in c or c["to"] == "publications.country":
                    continue                                   # written once per publication
                rows, basis = relevant_rows(frame, c, rules)
                filled = int(frame.loc[rows, c["column"]].notna().sum())
                out.append({"source": sid, "table": table["sheet"].strip(), "column": c["column"], "original name": names[c["column"]],
                            "standard name": c.get("property") or c.get("material") or c.get("dimension") or c["to"], "goes to": c["to"],
                            "counted on": basis, "rows": int(rows.sum()), "filled": filled, "missing": int(rows.sum()) - filled,
                            "missing %": round(100 * (1 - filled / rows.sum()), 1) if rows.sum() else None})
    return pd.DataFrame(out)
