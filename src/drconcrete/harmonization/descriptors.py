"""Mixture descriptors and concrete labels, calculated only when every needed quantity is reported."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from drconcrete.validation.rules import mixture_table, tests_table

VERSION = "1"
# cm = cementitious materials: cement and SCM. Fillers and other residues are not included.
FORMULAS = {
    "cementitious_content": "cement + SCM", "aggregate_content": "sand + coarse aggregate",
    "mixture_density": "sum of all quantities", "water_cement_ratio": "water / cement", "water_cementitious_ratio": "water / cm",
    "scm_percent": "100 * SCM / cm", "silica_fume_percent": "100 * silica fume / cm", "superplasticizer_percent": "100 * superplasticizer / cm",
    "sand_aggregate_ratio": "sand / (sand + coarse aggregate)", "aggregate_cementitious_ratio": "(sand + coarse aggregate) / cm",
    "aggregate_volume": "sand / density + coarse / density", "paste_volume": "absolute volume - aggregate volume - fiber volume",
    "fiber_volume_total": "sum of the fiber volume percentages", "fiber_aspect_ratio_calculated": "fiber length / fiber diameter"}
UNITS = {"cementitious_content": "kg/m3", "aggregate_content": "kg/m3", "mixture_density": "kg/m3", "scm_percent": "%", "silica_fume_percent": "%",
         "superplasticizer_percent": "%", "fiber_volume_total": "%"}


def add_descriptors(b, density: dict) -> None:
    note = "cm = cement and SCM, without fillers. Water in the admixture is not added. Not calculated when an ingredient is not reported. "\
        "UNSW and Stevens have no coarse aggregate column"
    for name, formula in FORMULAS.items():
        volume = f". Assumed densities: sand {density['sand']}, coarse {density['coarse']}" if name.endswith("volume") else ""
        b.add("transformations", transformation_id=f"DESCRIPTOR:{name}", name=name.replace("_", " "), version=VERSION, formula=formula, assumptions=note + volume)

    def store(table, target, name, value, inputs):
        if value is not None and np.isfinite(value):
            b.add("derived_values", derived_id=f"D{len(b.rows['derived_values']) + 1:06d}", target_table=table, target_id=target, property_id=name,
                  value=float(value), unit_id=UNITS.get(name, "1"), transformation_id=f"DESCRIPTOR:{name}", inputs=inputs)

    m = mixture_table(b)
    parts = pd.DataFrame(b.rows["mix_components"])
    absolute = set(parts.loc[parts["basis"] == "per_m3", "mix_id"])
    classes = {x["material_id"]: x["class_id"] for x in b.rows["materials"]}
    parts["head"] = parts["material_id"].map(classes).str.split(".").str[0]
    fibers_known = set(parts.loc[(parts["head"] == "fiber") & parts["quantity"].notna(), "mix_id"])
    m["coarse"] = m["coarse"] if "coarse" in m else np.nan
    aggregate = m["sand"] + m["coarse"].fillna(0).where(m["missing"] == 0)
    has_coarse = m["coarse"].notna()
    values = pd.DataFrame({
        "cementitious_content": m["cm"], "aggregate_content": aggregate, "mixture_density": m["total_mass"],
        "water_cement_ratio": m["water"] / m["cement"], "water_cementitious_ratio": m["water_cm"],
        "scm_percent": 100 * (m["cm"] - m["cement"]) / m["cm"], "silica_fume_percent": 100 * m["silica_fume"] / m["cm"],
        "superplasticizer_percent": m["sp_percent_cm"], "sand_aggregate_ratio": (m["sand"] / aggregate).where(has_coarse),
        "aggregate_cementitious_ratio": aggregate / m["cm"],
        "aggregate_volume": m["sand"] / density["sand"] + m["coarse"].fillna(0).where(m["missing"] == 0) / density["coarse"],
        "fiber_volume_total": m["fiber_volume_percent"].where(m.index.isin(fibers_known))})
    values["paste_volume"] = m["absolute_volume"] - values["aggregate_volume"] - m["fiber_volume_percent"] / 100
    for name in ("cementitious_content", "aggregate_content", "mixture_density", "aggregate_volume", "paste_volume"):
        values.loc[~values.index.isin(absolute), name] = np.nan           # ratios give no content per m3
    for row in values.itertuples():
        for name in values.columns:
            store("mix_designs", row.Index, name, getattr(row, name), row.Index)
    geometry: dict[str, dict] = {}
    for x in b.rows["measurements"]:
        if x["property_id"] in ("fiber_length", "fiber_diameter") and x["value"]:
            geometry.setdefault(x["specimen_id"], {})[x["property_id"]] = x
    owner = {s["specimen_id"]: s.get("material_id") for s in b.rows["specimens"]}
    for specimen, g in geometry.items():
        if len(g) == 2:
            store("materials", owner[specimen], "fiber_aspect_ratio_calculated", g["fiber_length"]["value"] / g["fiber_diameter"]["value"],
                  "; ".join(x["measurement_id"] for x in g.values()))


def add_labels(b, root: Path) -> None:
    """Labels from config/classification.yml. The name of a source database is never used."""
    rules = yaml.safe_load((root / "config" / "classification.yml").read_text(encoding="utf-8"))
    m, t = mixture_table(b), tests_table(b)
    at28 = t[(t["property_id"] == "compressive_strength") & (t["age_days"] == 28) & (t["statistic"] != "individual")].groupby("mix_id")["value"].max()
    parts = pd.DataFrame(b.rows["mix_components"])
    classes = {x["material_id"]: x["class_id"] for x in b.rows["materials"]}
    parts["class_id"] = parts["material_id"].map(classes)
    for name, rule in rules.items():
        if "min_strength_mpa" in rule:
            strength, water = m.index.map(at28).to_numpy(float), m["water_cm"].to_numpy(float)
            fails = (strength <= rule["min_strength_mpa"]) | (water >= rule["max_water_cm"])
            unknown = np.isnan(strength) | np.isnan(water)
            status = np.select([fails, unknown], ["not met", "undetermined"], "met")
        else:
            prefix = {"fiber": "fiber", "coarse": "aggregate.coarse"}[rule["ingredient"]]
            amount = parts[parts["class_id"].str.startswith(prefix)].groupby("mix_id")["quantity"].sum(min_count=1).reindex(m.index)
            positive = amount > 0
            met = positive if rule["ingredient"] == "fiber" else amount == 0
            status = np.select([amount.isna(), met], ["undetermined", "met"], "not met")
        for mix, s in zip(m.index, status):
            b.add("classifications", target_table="mix_designs", target_id=mix, label=name, assigned_by=f"{name} v1", status=str(s))
