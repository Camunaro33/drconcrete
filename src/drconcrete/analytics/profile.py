"""Describe source tables exactly as stored, without cleaning or converting anything."""
from __future__ import annotations

import csv
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

# Text that often stands for "no value". Counted separately from empty cells, never replaced.
MISSING_TOKENS = {"na", "n/a", "nan", "null", "none", "-", "--", "nr", "n.r.", "not reported", "not available"}


def read_grids(path: Path) -> dict[str, list[list]]:
    """Return {sheet name: rows}. Row 1 of the list is row 1 of the file."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as fh:
            return {"(csv)": [[c if c != "" else None for c in row] for row in csv.reader(fh)]}
    if suffix == ".xlsx":
        book = load_workbook(path, data_only=True)
        return {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in book.worksheets}
    return {}


def guess_header_row(rows: list[list], search: int = 10) -> int:
    """0-based index of the row with most text cells. A guess: it is reported for review."""
    scores = [sum(isinstance(c, str) and c.strip() != "" for c in row) for row in rows[:search]]
    return scores.index(max(scores)) if scores else 0


def join_headers(rows: list[list]) -> list[str | None]:
    """Combine stacked header rows. Group titles are spread over the columns they span."""
    width = max((len(r) for r in rows), default=0)
    parts = [[] for _ in range(width)]
    for level, row in enumerate(rows):
        current = None
        for j in range(width):
            cell = row[j] if j < len(row) else None
            if cell is not None and str(cell).strip():
                current = " ".join(str(cell).split())
            elif level == len(rows) - 1:
                current = None
            if current:
                parts[j].append(current)
    return [" / ".join(p) or None for p in parts]


def profile_grid(rows: list[list], header_rows: int | None = None) -> tuple[pd.DataFrame, dict]:
    """`header_rows` is the known number of header rows; without it, one row is guessed."""
    head = header_rows - 1 if header_rows else guess_header_row(rows)
    header = join_headers(rows[:header_rows]) if header_rows else (rows[head] if rows else [])
    body = [r for r in rows[head + 1:] if any(c is not None and str(c).strip() != "" for c in r)]
    width = max((len(r) for r in rows), default=0)
    out = []
    for j in range(width):
        cells = [r[j] if j < len(r) else None for r in body]
        filled = [c for c in cells if c is not None and str(c).strip() != ""]
        tokens = [c for c in filled if str(c).strip().lower() in MISSING_TOKENS]
        real = [c for c in filled if str(c).strip().lower() not in MISSING_TOKENS]
        numbers = pd.to_numeric(pd.Series(real, dtype=object), errors="coerce")
        n_num = int(numbers.notna().sum())
        texts = sorted({str(c).strip() for c, bad in zip(real, numbers.isna()) if bad})
        name = header[j] if j < len(header) else None
        own = rows[head][j] if rows and j < len(rows[head]) else None
        if not filled and own is None:      # decorative or empty column
            continue
        out.append({
            "column": get_column_letter(j + 1),
            "original_name": None if name is None else str(name),
            "populated": len(real),
            "empty": len(cells) - len(filled),
            "missing_tokens": len(tokens),
            "numeric": n_num,
            "text": len(real) - n_num,
            "zeros": int((numbers == 0).sum()),
            "min": numbers.min() if n_num else None,
            "max": numbers.max() if n_num else None,
            "unique": len({str(c).strip() for c in real}),
            "text_examples": " | ".join(texts[:12])[:500],
        })
    keys = [tuple("" if c is None else str(c).strip() for c in r) for r in body]
    info = {"header_row": head + 1, "data_rows": len(body), "columns": len(out),
            "exact_duplicate_rows": len(keys) - len(set(keys))}
    return pd.DataFrame(out), info
