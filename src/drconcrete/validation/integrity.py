"""Checks of the finished database: allowed values (Pandera), links between tables and original files."""
from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd
import pandera as pa

from drconcrete.provenance.register import file_hash

QUALITY = ["Q0", "Q1", "Q2", "Q3", "Q4", "Q5"]
MISSING = ["NOT_REPORTED", "NOT_MEASURED", "NOT_APPLICABLE", "UNKNOWN", "BELOW_DETECTION_LIMIT", "UNREADABLE", "INVALID", "ESTIMATED"]
text, number = pa.Column(str, coerce=True), pa.Column(float, nullable=True, coerce=True)
missing_code = pa.Column(object, pa.Check.isin(MISSING), nullable=True)

SCHEMAS = {
    "measurements": pa.DataFrameSchema(
        {"measurement_id": pa.Column(str, unique=True), "value": number, "missing_code": missing_code, "quality_code": pa.Column(str, pa.Check.isin(QUALITY)),
         "age_days": pa.Column(float, pa.Check.ge(0), nullable=True, coerce=True),
         "origin": pa.Column(str, pa.Check.isin(["measured", "calculated_by_source", "digitized", "estimated", "unknown"])),
         "statistic": pa.Column(str, pa.Check.isin(["individual", "mean", "unknown"]))},
        checks=pa.Check(lambda t: t["value"].notna() | t["value_text"].notna() | t["missing_code"].notna(), name="value, text or missing code")),
    "mix_components": pa.DataFrameSchema(
        {"component_id": pa.Column(str, unique=True), "quantity": pa.Column(float, pa.Check.ge(0), nullable=True, coerce=True), "missing_code": missing_code,
         "basis": pa.Column(str, pa.Check.isin(["per_m3", "ratio_to_cm", "volume_percent"]))},
        checks=pa.Check(lambda t: t["quantity"].notna() ^ t["missing_code"].notna(), name="quantity or missing code, never both")),
    "specimen_dimensions": pa.DataFrameSchema({"specimen_id": text, "value": pa.Column(float, pa.Check.gt(0), coerce=True)}),
    "provenance": pa.DataFrameSchema(
        {"provenance_id": pa.Column(unique=True), "file_id": text, "sheet": text, "source_row": pa.Column(int, pa.Check.ge(1), coerce=True), "source_column": text,
         "extraction_method": text, "import_run_id": text}),
    "derived_values": pa.DataFrameSchema({"derived_id": pa.Column(str, unique=True), "value": pa.Column(float, coerce=True), "transformation_id": text, "inputs": text}),
    "duplicate_candidates": pa.DataFrameSchema(
        {"confidence": pa.Column(float, pa.Check.in_range(0, 1), coerce=True), "decision": pa.Column(str, pa.Check.isin(["open", "confirmed", "rejected"])), "method": text}),
    "classifications": pa.DataFrameSchema({"status": pa.Column(str, pa.Check.isin(["met", "not met", "undetermined"])), "assigned_by": text}),
    "source_versions": pa.DataFrameSchema({"version": text, "licence": text}),
    "source_files": pa.DataFrameSchema({"sha256": pa.Column(str, pa.Check.str_matches(r"^[0-9a-f]{64}$"))}),
}
KEYS = {"measurements": "measurement_id", "mix_components": "component_id", "mix_designs": "mix_id", "specimens": "specimen_id", "materials": "material_id",
        "publications": "publication_id", "histories": "history_id"}


def validate(database: Path, root: Path) -> pd.DataFrame:
    """One line per check, with the number of problems."""
    con = duckdb.connect(str(database), read_only=True)
    lines = []

    def report(check, problems, example=""):
        lines.append({"check": check, "problems": int(problems), "example": str(example)[:120]})

    try:
        for table, schema in SCHEMAS.items():
            frame = con.execute(f"SELECT * FROM {table}").df()
            try:
                schema.validate(frame, lazy=True)
                report(f"Allowed values: {table} ({len(frame):,} rows)", 0)
            except pa.errors.SchemaErrors as error:
                cases = error.failure_cases
                report(f"Allowed values: {table} ({len(frame):,} rows)", len(cases), cases.iloc[0][["column", "check", "failure_case"]].tolist())
        for table, column in (("provenance", "target_id"), ("quality_flags", "target_id"), ("derived_values", "target_id"), ("classifications", "target_id"),
                              ("duplicate_candidates", "id_a"), ("duplicate_candidates", "id_b")):
            kinds = [r[0] for r in con.execute(f"SELECT DISTINCT target_table FROM {table}").fetchall()]
            for kind in kinds:
                if kind in KEYS:
                    lost = con.execute(f"SELECT {column} FROM {table} WHERE target_table = ? AND {column} NOT IN (SELECT {KEYS[kind]} FROM {kind})", [kind]).fetchall()
                    report(f"Links: {table}.{column} to {kind}", len(lost), lost[0][0] if lost else "")
                elif kind not in ("specimen_dimensions", "history_steps"):
                    report(f"Links: {table} names an unknown table", 1, kind)
        for table, key, field in (("measurements", "measurement_id", "value"), ("mix_components", "component_id", "quantity")):
            lost = con.execute(f"SELECT {key} FROM {table} WHERE {key} NOT IN (SELECT target_id FROM provenance WHERE target_table = ?)", [table]).fetchall()
            report(f"Every {field} of {table} has an original cell", len(lost), lost[0][0] if lost else "")
        lost = con.execute("SELECT derived_id FROM derived_values WHERE transformation_id NOT IN (SELECT transformation_id FROM transformations WHERE formula IS NOT NULL)").fetchall()
        report("Every calculated value has a formula", len(lost), lost[0][0] if lost else "")
        for path, sha in con.execute("SELECT path, sha256 FROM source_files").fetchall():
            file = root / path
            report(f"Checksum: {file.name}", 0 if file.exists() and file_hash(file) == sha else 1, "" if file.exists() else "file not found")
    finally:
        con.close()
    return pd.DataFrame(lines)
