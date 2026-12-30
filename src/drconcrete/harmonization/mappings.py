"""Load the column mappings and check them against the original files and the registries."""
from __future__ import annotations

import re
from pathlib import Path

import yaml
from openpyxl.utils import get_column_letter

from drconcrete.analytics.profile import read_grids

MAPPINGS = {"DB001": "rice.yml", "DB002": "unsw_uhpc.yml", "DB003": "stevens_uhpc.yml", "DB004": "boxcrete.yml"}
TARGET_VIEWS = {"material_properties"}          # stored as measurements on a material specimen
CONFIDENCE = {"high", "medium", "low"}


def load_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_all(root: Path) -> dict:
    config = root / "config"
    folder = config / "mappings"
    return {"maps": {s: load_yaml(folder / f) for s, f in MAPPINGS.items()},
            "values": {"DB002": load_yaml(folder / "unsw_uhpc_values.yml")},
            "questions": load_yaml(folder / "questions.yml"),
            "properties": load_yaml(config / "properties.yml"), "units": load_yaml(config / "units.yml"),
            "materials": load_yaml(config / "materials.yml"),
            "sources": {s["source_id"]: s for s in load_yaml(config / "sources.yml")["sources"]}}


def clean(text) -> str:
    """Used only to compare texts. The original is what gets stored."""
    return re.sub(r"\s+", " ", re.sub(r"_x[0-9a-fA-F]{4}_", "", str(text))).strip()


def original(root: Path, cfg: dict, source_id: str, name: str) -> Path:
    return root / "data" / "raw" / cfg["sources"][source_id]["folder"] / "original" / name


def grids(root: Path, cfg: dict) -> dict:
    """Read each mapped file once: {(source, file): {sheet: rows}}."""
    found = {}
    for source_id, mapping in cfg["maps"].items():
        for table in mapping["tables"]:
            found[source_id, table["file"]] = read_grids(original(root, cfg, source_id, table["file"]))
    return found


def used_columns(rows: list[list]) -> set[str]:
    return {get_column_letter(j + 1) for r in rows for j, c in enumerate(r) if c is not None and str(c).strip()}


def schema_columns(root: Path) -> dict[str, set[str]]:
    import duckdb
    from drconcrete.database.migrate import migrate
    con = duckdb.connect(":memory:")
    migrate(con, root / "database" / "migrations")
    out: dict[str, set[str]] = {}
    for table, column in con.execute("SELECT table_name, column_name FROM information_schema.columns").fetchall():
        out.setdefault(table, set()).add(column)
    return out


def check_registries(root: Path, cfg: dict) -> list[str]:
    """Checks that need no original file."""
    problems = []
    tables = schema_columns(root)
    questions_used = set()
    for source_id, mapping in cfg["maps"].items():
        value_maps = cfg["values"].get(source_id, {})
        for table in mapping["tables"]:
            where = f"{source_id} {table['sheet'].strip()}"
            letters = [c["column"] for c in table["columns"]]
            problems += [f"{where}: column {x} is mapped more than once" for x in sorted({x for x in letters if letters.count(x) > 1})]
            for c in table["columns"]:
                here = f"{where} column {c['column']}"
                target, _, field = c["to"].partition(".")
                if target not in tables or (field and field not in tables[target]):
                    problems.append(f"{here}: {c['to']} is not in the schema")
                for key, registry in (("property", "properties"), ("material", "materials"), ("unit", "units"), ("question", "questions")):
                    if key in c and c[key] not in cfg[registry]:
                        problems.append(f"{here}: unknown {key} {c[key]}")
                if "value_map" in c and c["value_map"] not in value_maps:
                    problems.append(f"{here}: unknown value map {c['value_map']}")
                if c.get("confidence") not in CONFIDENCE:
                    problems.append(f"{here}: confidence missing")
                if c.get("confidence") == "low" and "question" not in c:
                    problems.append(f"{here}: low confidence without a question")
                if target == "measurements" and not field and "unit" in c:
                    unit, prop = cfg["units"].get(c["unit"], {}), cfg["properties"].get(c.get("property"), {})
                    if unit.get("to", c["unit"]) != prop.get("unit"):
                        problems.append(f"{here}: unit {c['unit']} does not lead to {prop.get('unit')}")
                questions_used.add(c.get("question"))
        for name, entries in value_maps.items():
            for text, v in entries.items():
                if name == "specimen_size" or name == "curing_method":
                    continue
                registry = cfg["properties"] if name.endswith("_standard") else cfg["materials"]
                if v["to"] not in registry:
                    problems.append(f"{source_id} {name}: '{text}' leads to unknown {v['to']}")
        for block in mapping.get("composition", {}).get("blocks", []):
            if block["material"] not in cfg["materials"]:
                problems.append(f"{source_id} {block['sheet']}: unknown material {block['material']}")
    return problems


def check_files(cfg: dict, data: dict) -> list[str]:
    """Every column of every table is mapped, and every text has a proposed standard name."""
    problems = []
    for source_id, mapping in cfg["maps"].items():
        for table in mapping["tables"]:
            sheets = data[source_id, table["file"]]
            where = f"{source_id} {table['sheet'].strip()}"
            if table["sheet"] not in sheets:
                problems.append(f"{where}: sheet not found")
                continue
            rows = sheets[table["sheet"]]
            mapped = {c["column"] for c in table["columns"]}
            problems += [f"{where}: column {x} is not mapped" for x in sorted(used_columns(rows) - mapped)]
            problems += [f"{where}: column {x} does not exist" for x in sorted(mapped - used_columns(rows))]
            index = {get_column_letter(j + 1): j for j in range(max(len(r) for r in rows))}
            for c in table["columns"]:
                if "value_map" not in c:
                    continue
                known = cfg["values"][source_id][c["value_map"]]
                texts = {clean(r[index[c["column"]]]) for r in rows[table["header_rows"]:] if r[index[c["column"]]] is not None}
                problems += [f"{where} column {c['column']}: no standard name for '{t}'" for t in sorted(texts - set(known) - {""})]
        if "composition" in mapping:
            problems += check_composition(source_id, mapping, data)
    return problems


def check_composition(source_id: str, mapping: dict, data: dict) -> list[str]:
    """Every row and every sheet of the composition part is covered."""
    problems = []
    rules = mapping["composition"]
    sheets = data[source_id, rules["file"]]
    covered: dict[str, set[int]] = {}
    for b in rules["blocks"]:
        column = [clean(r[_index(b["property_column"])] or "") for r in sheets[b["sheet"]]]
        for row in range(b["first_row"], b["last_row"] + 1):
            covered.setdefault(b["sheet"], set()).add(row)
            if column[row - 1] not in rules["row_labels"]:
                problems.append(f"{source_id} {b['sheet'].strip()} row {row}: '{column[row - 1]}' is not mapped")
    for name, rows in sheets.items():
        if name in {t["sheet"] for t in mapping["tables"]} | {o["sheet"] for o in mapping["other_sheets"]}:
            continue
        if name not in covered:
            problems.append(f"{source_id}: sheet '{name}' is not mapped")
            continue
        for i, r in enumerate(rows, 1):
            numbers = [c for c in r if isinstance(c, (int, float))]
            if numbers and i not in covered[name]:
                problems.append(f"{source_id} {name.strip()} row {i}: numbers outside the mapped blocks")
    return problems


def _index(letter: str) -> int:
    from openpyxl.utils import column_index_from_string
    return column_index_from_string(letter) - 1
