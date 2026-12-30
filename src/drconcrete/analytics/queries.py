"""Read-only queries used by the application and by exports."""
from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd

from drconcrete import __version__

NAMES = {"DB001": "Rice", "DB002": "UNSW", "DB003": "Stevens (Mahjoubi & Bao)", "DB004": "BOxCrete"}
DESCRIPTORS = ["cementitious_content", "aggregate_content", "mixture_density", "water_cement_ratio", "water_cementitious_ratio", "scm_percent",
               "silica_fume_percent", "superplasticizer_percent", "sand_aggregate_ratio", "aggregate_cementitious_ratio", "absolute_volume",
               "aggregate_volume", "paste_volume", "fiber_volume_total"]


SCM = {"fly_ash": "fly ash", "slag": "slag", "silica_fume": "silica fume", "calcined_clay": "calcined clay or metakaolin", "metakaolin": "calcined clay or metakaolin",
       "nano_silica": "nano-silica", "rice_husk_ash": "rice husk ash", "natural_pozzolan": "natural pozzolan"}
SCM_CONTENT = {f"scm_content_{name.split()[0].replace('-', '_')}": name for name in dict.fromkeys(SCM.values())}      # columns in kg/m3
PER_M3 = ["scm_content", *SCM_CONTENT, "cement_content", "cementitious_content", "aggregate_content", "mixture_density", "aggregate_volume", "paste_volume", "fiber_volume_total"]
NO_FIBER, EMPTY_FIBER, NO_FIBER_COLUMN = "no fibers (reported as 0)", "not reported (empty cell)", "not reported (no fiber column in source)"
SP_DOSAGE_ONLY = "type not reported (dosage only)"
SP_TYPE = {"admixture.sp.pce": "polycarboxylate", "admixture.sp.naphthalene": "naphthalene", "admixture.sp.acrylic": "acrylic", "admixture.vma": "viscosity agent",
           "admixture.sp": "described, chemistry not stated"}


def correct_volume(mixes: pd.DataFrame, enabled: bool, settings: dict) -> pd.DataFrame:
    """Show per-m3 quantities for a mixture of exactly 1 m3. One factor per mixture, so ratios stay the same. The database is not changed."""
    rule, out = settings["correction"], mixes.copy()
    if rule["apply_to"] not in ("above_1m3", "all"):
        raise ValueError("apply_to must be above_1m3 or all")
    volume = out["absolute_volume"]
    affected = volume > 1 + rule["tolerance"]
    if rule["apply_to"] == "all":
        affected |= volume < 1 - rule["tolerance"]
    out["volume_corrected"] = affected & out["source_id"].isin(rule["sources"]) & enabled
    out["volume_factor"] = (1 / volume).where(out["volume_corrected"], 1.0)
    for name in PER_M3:
        out[name] = out[name] * out["volume_factor"]
    out["volume_as_reported"] = volume
    out["absolute_volume"] = volume * out["volume_factor"]
    return out


def correct_results(tests: pd.DataFrame) -> pd.DataFrame:
    """Global warming potential is given per m3, so it follows the quantities. Measured properties do not change."""
    out = tests.copy()
    out["value_as_reported"] = out["value"]
    per_m3 = out["property_id"] == "global_warming_potential"
    out.loc[per_m3, "value"] = out["value"] * out["volume_factor"]
    return out


def query(database: Path, sql: str, parameters: list | None = None) -> pd.DataFrame:
    """Open, read and close, so that the database can be rebuilt while the application runs."""
    con = duckdb.connect(str(database), read_only=True)
    try:
        return con.execute(sql, parameters or []).df()
    finally:
        con.close()


def mixtures(database: Path) -> pd.DataFrame:
    """One line per mixture with descriptors, labels, quality and publication."""
    base = query(database, """
        SELECT d.mix_id, v.source_id, d.original_label, d.mix_kind, coalesce(p.doi, p.source_key) AS publication, p.doi, p.citation, p.year, p.country,
               q.quality_code AS mixture_quality FROM mix_designs d JOIN source_versions v ON v.source_version_id = d.source_version_id
        LEFT JOIN publications p ON p.publication_id = d.publication_id JOIN mix_quality q ON q.mix_id = d.mix_id""").set_index("mix_id")
    derived = query(database, "SELECT target_id, property_id, value FROM derived_values WHERE target_table = 'mix_designs'")
    base = base.join(derived.pivot(index="target_id", columns="property_id", values="value"))
    labels = query(database, "SELECT target_id, label, status FROM classifications WHERE target_table = 'mix_designs'")
    base = base.join(labels.pivot(index="target_id", columns="label", values="status"))
    used = query(database, """
        SELECT c.mix_id, c.quantity, c.unit_id, m.class_id FROM mix_components c JOIN materials m USING (material_id) WHERE c.quantity > 0""")
    head = used["class_id"].str.split(".").str
    scm = used[head[0] == "scm"].assign(kind=head[1].str.replace(r"_[fc]$", "", regex=True).str.replace("_", " "))
    # SCM quantities in kg/m3, and the SCM with the largest quantity. A reported zero stays zero, a source with ratios only stays empty.
    every = query(database, """SELECT c.mix_id, c.quantity, c.unit_id, split_part(m.class_id, '.', 2) AS kind FROM mix_components c JOIN materials m USING (material_id)
                               WHERE split_part(m.class_id, '.', 1) = 'scm' AND c.quantity IS NOT NULL""")
    every["kind"] = every["kind"].str.replace(r"_[fc]$", "", regex=True).map(SCM).fillna("other SCM")
    amount = every[every["unit_id"] == "kg/m3"].groupby(["mix_id", "kind"])["quantity"].sum().unstack()
    for column, name in SCM_CONTENT.items():
        base[column] = amount[name] if name in amount else float("nan")
    base["scm_content"] = amount.sum(axis=1, min_count=1)
    share = every[every["quantity"] > 0].groupby(["mix_id", "kind"])["quantity"].sum().reset_index().sort_values(["quantity", "kind"], ascending=[False, True])
    main, count = share.groupby("mix_id")["kind"].first(), share.groupby("mix_id").size()
    base["scm_type"] = (main + count.map(lambda n: " + others" if n > 1 else "")).reindex(base.index).fillna("no SCM")
    base["binder"] = scm.groupby("mix_id")["kind"].agg(lambda k: "cement + " + " + ".join(sorted(set(k))))
    base["binder"] = base["binder"].fillna("cement only")
    cement = used[(head[0] == "cement") & (used["unit_id"] == "kg/m3")]
    base["cement_content"] = cement.groupby("mix_id")["quantity"].sum()
    fiber = used[head[0] == "fiber"].assign(kind=head[1].fillna("material not stated"))
    base["fiber_type"] = fiber.groupby("mix_id")["kind"].agg(lambda k: " + ".join(sorted(set(k))))
    other = query(database, """SELECT c.mix_id, bool_or(c.quantity = 0) AS zero FROM mix_components c JOIN materials m USING (material_id)
                               WHERE split_part(m.class_id, '.', 1) = 'fiber' GROUP BY 1""").set_index("mix_id")["zero"]
    without = other.map(lambda z: NO_FIBER if z is True or z == 1 else EMPTY_FIBER).reindex(base.index).fillna(NO_FIBER_COLUMN)
    base["fiber_type"] = base["fiber_type"].fillna(without)
    sp = query(database, """SELECT c.mix_id, m.class_id, m.original_name, c.quantity FROM mix_components c JOIN materials m USING (material_id)
                            WHERE split_part(m.class_id, '.', 1) = 'admixture'""")
    sp["kind"] = sp["class_id"].map(SP_TYPE).fillna("other admixture").mask((sp["class_id"] == "admixture.sp") & sp["original_name"].isna(), SP_DOSAGE_ONLY)
    sp["kind"] = sp["kind"].mask(sp["quantity"] == 0, "none (reported as 0)")
    base["sp_type"] = sp.groupby("mix_id")["kind"].agg(lambda k: " + ".join(sorted(set(k))))
    base["sp_type"] = base["sp_type"].fillna("not reported")
    base["source"] = base["source_id"].map(NAMES)
    for name in DESCRIPTORS:
        if name not in base:
            base[name] = float("nan")
    return base.reset_index()


def results(database: Path) -> pd.DataFrame:
    """One line per test result on a mixture. Individual replicates are kept."""
    return query(database, """
        WITH curing AS (SELECT h.specimen_id, any_value(h.description) AS curing, max(CASE WHEN s.property_id = 'curing_temperature' THEN s.value END) AS curing_temperature,
                        max(CASE WHEN s.property_id = 'relative_humidity' THEN s.value END) AS curing_humidity
                        FROM histories h JOIN history_steps s USING (history_id) GROUP BY 1),
             size AS (SELECT specimen_id, string_agg(dimension || ' ' || value || ' ' || unit_id, ', ' ORDER BY dimension) AS size FROM specimen_dimensions GROUP BY 1)
        SELECT m.measurement_id, s.mix_id, m.property_id, p.family, m.value, m.unit_id AS unit, m.age_days, m.statistic, m.origin, m.quality_code,
               m.missing_code, s.shape, size.size, t.standard, c.curing, c.curing_temperature, c.curing_humidity
        FROM measurements m JOIN specimens s ON s.specimen_id = m.specimen_id JOIN properties p ON p.property_id = m.property_id
        LEFT JOIN test_methods t ON t.method_id = m.method_id LEFT JOIN size ON size.specimen_id = s.specimen_id
        LEFT JOIN curing c ON c.specimen_id = coalesce(s.parent_specimen_id, s.specimen_id)
        WHERE s.mix_id IS NOT NULL ORDER BY m.measurement_id""")


def pairs(tests: pd.DataFrame, x: str, y: str) -> pd.DataFrame:
    """Two properties of the same mixture. When both ages are known they must be equal. When one is not reported, the pair is kept and marked."""
    a, b = (tests[(tests["property_id"] == p) & tests["value"].notna() & (tests["statistic"] != "individual")] for p in (x, y))
    t = b.merge(a[["mix_id", "measurement_id", "value", "unit", "age_days", "quality_code"]], on="mix_id", suffixes=("", "_x"))
    known = t["age_days"].notna() & t["age_days_x"].notna()
    t = t[~known | (t["age_days"] == t["age_days_x"])].copy()
    t["same_age_known"] = known
    t["pair_age"] = t["age_days"].fillna(t["age_days_x"])
    t["quality_code"] = t[["quality_code", "quality_code_x"]].max(axis=1).mask((t["quality_code"] == "Q0") | (t["quality_code_x"] == "Q0"), "Q0")
    t["measurement_id"] = t["measurement_id"] + " and " + t["measurement_id_x"]
    return t.reset_index(drop=True)


def material_group(class_id: str) -> str:
    head, kind = (class_id.split(".") + [""])[:2]
    kind = kind.replace("_", " ")
    if head == "scm":
        return SCM.get(kind.removesuffix(" f").removesuffix(" c").replace(" ", "_"), "other SCM")
    return {"cement": "cement", "filler": f"{kind.replace('caco3', 'CaCO3') or 'other'} filler"}.get(head, kind or head)


def chemistry(database: Path) -> pd.DataFrame:
    """One line per reported constituent of a material used in a mixture, with its original cell. Only UNSW gives them."""
    t = query(database, """
        SELECT c.mix_id, m.class_id, m.original_name AS material, x.property_id, x.value, x.unit_id AS unit, x.quality_code, x.measurement_id, p.sheet, p.source_row AS "row",
               p.source_column AS "column", f.flag FROM mix_components c JOIN materials m USING (material_id) JOIN chemical_composition x USING (material_id)
        LEFT JOIN provenance p ON p.target_table = 'measurements' AND p.target_id = x.measurement_id AND p.target_field = 'value'
        LEFT JOIN (SELECT target_id, string_agg(message, '; ') AS flag FROM quality_flags WHERE target_table = 'materials' AND rule = 'composition_sum' GROUP BY 1) f ON f.target_id = m.material_id
        WHERE c.quantity > 0 AND x.value IS NOT NULL ORDER BY c.component_id, x.measurement_id""")
    t["group"] = t["class_id"].map(material_group)
    t["constituent"] = t["property_id"].str.removeprefix("oxide_").str.replace("_", " ")
    return t.drop_duplicates(["mix_id", "measurement_id"])


def one_composition(table: pd.DataFrame) -> pd.DataFrame:
    """One value per mixture, material group and constituent, for charts. Q3 and Q4 values, and materials with several different reported values, are left out."""
    good = table[~table["quality_code"].isin(["Q3", "Q4"])]
    keys = ["mix_id", "group", "constituent"]
    several = table.groupby(keys)["value"].nunique()
    t = good.drop_duplicates(keys).set_index(keys)
    return t[several.reindex(t.index) == 1].reset_index()


def repeated_in_unsw(database: Path) -> set[str]:
    """Stevens results that probably repeat a UNSW result. UNSW is kept because it gives the publication. Pairs reviewed as "not a duplicate" are left out."""
    return set(query(database, """SELECT DISTINCT unnest([id_a, id_b]) AS id FROM duplicate_candidates WHERE relation = 'same_test_in_two_databases' AND decision <> 'rejected'
                                  AND target_table = 'measurements'""")["id"].loc[lambda s: s.str.startswith("DB003")])


def composition(database: Path, mix_id: str) -> pd.DataFrame:
    return query(database, """
        SELECT c.component_id, k.name AS material, m.original_name AS name_in_source, c.quantity, c.unit_id AS unit, c.basis, c.missing_code,
               f.value AS fiber_volume_percent FROM mix_components c JOIN materials m USING (material_id) JOIN material_classes k USING (class_id)
        LEFT JOIN derived_values f ON f.target_id = c.component_id AND f.property_id = 'fiber_volume_percent'
        WHERE c.mix_id = ? ORDER BY c.component_id""", [mix_id])


def trace(database: Path, table: str, target: str) -> pd.DataFrame:
    """Every original cell behind a value, first one first."""
    return query(database, """
        SELECT p.target_field AS field, p.relation, p.original_value, p.original_unit, v.source_id, v.version, v.doi AS dataset_doi, v.licence, f.path AS file, f.sha256,
               p.sheet, p.source_row AS "row", p.source_column AS "column", b.doi, b.source_key, b.citation, p.publication_page, p.publication_table,
               p.publication_figure, p.extraction_method, t.formula, t.name AS transformation, p.import_run_id
        FROM provenance p JOIN source_files f USING (file_id) JOIN source_versions v USING (source_version_id)
        LEFT JOIN publications b USING (publication_id) LEFT JOIN transformations t USING (transformation_id)
        WHERE p.target_table = ? AND p.target_id = ? ORDER BY p.provenance_id""", [table, target])


def flags(database: Path, target: str) -> pd.DataFrame:
    return query(database, "SELECT quality_code, rule, message, decided_by FROM quality_flags WHERE target_id = ? ORDER BY quality_code DESC", [target])


def duplicates_of(database: Path, target: str) -> pd.DataFrame:
    return query(database, """SELECT CASE WHEN id_a = ? THEN id_b ELSE id_a END AS other, relation, method, confidence, decision
                              FROM duplicate_candidates WHERE ? IN (id_a, id_b)""", [target, target])


def export_package(database: Path, table: pd.DataFrame, kind: str, description: str, correction: dict | None = None, terms: dict | None = None) -> bytes:
    """ZIP with the data, one provenance line per original cell, and the source licences."""
    con = duckdb.connect(str(database), read_only=True)
    try:
        con.register("chosen", table[["measurement_id", "mix_id"]].drop_duplicates())
        cells = con.execute("""
            SELECT p.target_table, p.target_id, p.target_field, p.relation, p.original_value, p.original_unit, v.source_id, v.version, f.path AS file, p.sheet,
                   p.source_row, p.source_column, b.doi, b.source_key, p.transformation_id, p.import_run_id
            FROM provenance p JOIN source_files f USING (file_id) JOIN source_versions v USING (source_version_id) LEFT JOIN publications b USING (publication_id)
            WHERE (p.target_table = 'measurements' AND p.target_id IN (SELECT measurement_id FROM chosen))
               OR (p.target_table = 'mix_components' AND p.target_id IN (SELECT component_id FROM mix_components WHERE mix_id IN (SELECT mix_id FROM chosen)))
            ORDER BY p.provenance_id""").df()
        sources = con.execute("""SELECT v.source_id, s.name, s.publisher AS authors, v.version, v.doi, s.landing_page, v.licence, v.allows_commercial_use
                                 FROM source_versions v JOIN data_sources s USING (source_id) ORDER BY 1""").df()
        parts = con.execute("""SELECT c.mix_id, c.component_id, m.class_id, m.original_name, c.quantity, c.unit_id, c.basis, c.missing_code FROM mix_components c
                               JOIN materials m USING (material_id) WHERE c.mix_id IN (SELECT mix_id FROM chosen) ORDER BY 2""").df()
        run = con.execute("SELECT import_run_id, started_at FROM import_runs").df()
    finally:
        con.close()
    sources = sources[sources["source_id"].isin(table["source_id"].unique())]
    factor = table.drop_duplicates("mix_id").set_index("mix_id")["volume_factor"] if "volume_factor" in table else None
    parts["quantity_as_reported"] = parts["quantity"]
    if factor is not None:
        parts["volume_factor"] = parts["mix_id"].map(factor).where(parts["basis"] == "per_m3", 1.0)
        parts["quantity"] = parts["quantity"] * parts["volume_factor"]
    files = {}
    for name, frame in {"data": table, "ingredients": parts}.items():
        if kind == "CSV":
            files[f"{name}.csv"] = frame.to_csv(index=False).encode("utf-8-sig")
        elif kind == "JSON":
            files[f"{name}.json"] = frame.to_json(orient="records", force_ascii=False, indent=1).encode("utf-8")
        else:
            buffer = io.BytesIO()
            if kind == "Excel":
                frame.to_excel(buffer, index=False)
            else:
                frame.to_parquet(buffer, index=False)
            files[f"{name}.{'xlsx' if kind == 'Excel' else 'parquet'}"] = buffer.getvalue()
    files["provenance.csv"] = cells.to_csv(index=False).encode("utf-8-sig")
    manifest = {"drconcrete_version": __version__, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "filters": description, "results": len(table),
                "mixtures": int(table["mix_id"].nunique()), "import_run": run.iloc[0].to_dict(), "sources": json.loads(sources.to_json(orient="records")),
                "volume_correction": correction or "off, quantities as reported",
                "commercial_use_allowed_by_all_sources": bool(sources["allows_commercial_use"].all())}
    files["manifest.json"] = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
    files["LICENCES.txt"] = ("Cite each dataset and respect its licence.\n\n" + "\n\n".join(
        f"{r.name_}\nAuthors: {r.authors}\nVersion: {r.version}\nLink: {'https://doi.org/' + r.doi if r.doi else r.landing_page}\nLicence: {r.licence}"
        + ("" if r.allows_commercial_use else "\nCommercial use is NOT allowed.") for r in sources.rename(columns={"name": "name_"}).itertuples())).encode("utf-8")
    if terms:
        files["DISCLAIMER.txt"] = "\n\n".join([f"DrConcrete, {terms['identity']}\n{terms['purpose']}"] + [
            "\n\n".join(terms[language]["points"]).replace("**", "") for language in ("English", "Français")]).encode("utf-8-sig")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return out.getvalue()
