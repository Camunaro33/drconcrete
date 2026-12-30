"""Automatic checks applied at import. They add flags and a quality code, and change no value."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

CEMENTITIOUS = ("cement", "scm")
OXIDES = {"oxide_CaO", "oxide_SiO2", "oxide_Al2O3", "oxide_Fe2O3", "oxide_K2O", "oxide_Na2O", "oxide_SO3", "oxide_MgO",
          "oxide_MnO", "oxide_Mn3O4", "oxide_TiO2", "oxide_P2O5"}


def group_of(class_id: str) -> str:
    """Ingredient group used to compare mixtures."""
    head = class_id.split(".")
    if head[0] in ("cement", "water", "fiber", "admixture", "residue", "recycled"):
        return head[0]
    if class_id.startswith("scm.fly_ash"):
        return "fly_ash"
    if class_id.startswith("aggregate"):
        return "sand" if head[1] == "fine" else "coarse"
    return {"calcined_clay": "metakaolin", "silica_flour": "quartz"}.get(head[-1], head[-1])


def mixture_table(b) -> pd.DataFrame:
    """One line per mixture: quantities by group, water/cm, and what is missing."""
    classes = {m["material_id"]: m["class_id"] for m in b.rows["materials"]}
    c = pd.DataFrame(b.rows["mix_components"])
    c["class_id"] = c["material_id"].map(classes)
    c["group"] = c["class_id"].map(group_of)
    c["is_cm"] = c["class_id"].str.split(".").str[0].isin(CEMENTITIOUS)
    fiber = pd.Series({d["target_id"]: d["value"] for d in b.rows["derived_values"] if d["property_id"] == "fiber_volume_percent"}, dtype=float)
    c["fiber_volume"] = c["component_id"].map(fiber)
    percent = c["basis"] == "volume_percent"
    c.loc[percent, "fiber_volume"] = c.loc[percent, "quantity"]
    wide = c[~percent].groupby(["mix_id", "group"])["quantity"].sum(min_count=1).unstack()   # not reported stays empty
    wide["cm"] = c[c["is_cm"]].groupby("mix_id")["quantity"].sum()
    wide["water_cm"] = wide["water"] / wide["cm"]
    wide["sp_percent_cm"] = 100 * wide["admixture"] / wide["cm"]
    wide["fiber_volume_percent"] = c.groupby("mix_id")["fiber_volume"].sum()
    missing = c[c["missing_code"].notna() & ~c["group"].isin(["fiber"])].groupby("mix_id").size()
    wide["missing"] = missing.reindex(wide.index).fillna(0)
    per_m3 = c[c["basis"] == "per_m3"].groupby("mix_id")["quantity"].sum()
    wide["total_mass"] = per_m3.where(wide["missing"].reindex(per_m3.index) == 0)
    volume = {d["target_id"]: d["value"] for d in b.rows["derived_values"] if d["property_id"] == "absolute_volume"}
    wide["absolute_volume"] = pd.Series(volume, dtype=float)
    info = pd.DataFrame(b.rows["mix_designs"]).set_index("mix_id")
    return wide.join(info[["publication_id", "original_label", "source_version_id"]])


def tests_table(b) -> pd.DataFrame:
    """One line per result on a mixture, with the curing and specimen description used to compare tests."""
    m = pd.DataFrame(b.rows["measurements"])
    s = pd.DataFrame(b.rows["specimens"]).set_index("specimen_id")
    m["mix_id"] = m["specimen_id"].map(s["mix_id"])
    m["parent"] = m["specimen_id"].map(s["parent_specimen_id"]).fillna(m["specimen_id"])
    m["source_id"] = m["measurement_id"].str[:5]
    sizes: dict[str, list] = {}
    for d in b.rows["specimen_dimensions"]:
        sizes.setdefault(d["specimen_id"], []).append((d["dimension"], d["value"]))
    curing_of = {h["history_id"]: h["specimen_id"] for h in b.rows["histories"]}
    curing: dict[str, list] = {}
    for h in b.rows["history_steps"]:
        curing.setdefault(curing_of[h["history_id"]], []).append((h["property_id"], h.get("value"), h.get("description")))
    m["size"] = m["specimen_id"].map(lambda x: str(sorted(sizes.get(x, []))))
    m["curing"] = m["parent"].map(lambda x: str(curing.get(x, [])))
    return m[m["mix_id"].notna()].copy()


def outside(value, limits) -> bool:
    return value is not None and not pd.isna(value) and not limits[0] <= value <= limits[1]


def screen(b, table: str, target: str, name: str, value, rule: dict, note: str = "") -> None:
    for level, code in (("serious", "Q3"), ("review", "Q2")):
        if level in rule and outside(value, rule[level]):
            b.flag(table, target, f"{name}_{level}", code, f"{value:.4g} is outside {rule[level][0]} to {rule[level][1]}{note}")
            return


def apply_rules(b, root: Path) -> None:
    rules = yaml.safe_load((root / "config" / "validation_rules.yml").read_text(encoding="utf-8"))
    mixes, tests = mixture_table(b), tests_table(b)
    for m in b.rows["measurements"]:
        if m["property_id"] in rules["measurements"]:
            screen(b, "measurements", m["measurement_id"], m["property_id"], m["value"], rules["measurements"][m["property_id"]])
        if m.get("age_days") is not None:
            screen(b, "measurements", m["measurement_id"], "age", m["age_days"], rules["ages_days"])
    for c in b.rows["mix_components"]:
        if c["quantity"] is not None and c["quantity"] < 0:
            b.flag("mix_components", c["component_id"], "negative_quantity", "Q3", "Negative quantity")
    for name, rule in rules["mixtures"].items():
        note = ", with assumed densities" if name == "absolute_volume" else ""
        for mix, value in mixes[name].dropna().items():
            screen(b, "mix_designs", mix, name, value, rule, note)
    for h in b.rows["history_steps"]:
        if h["property_id"] in rules["conditions"]:
            screen(b, "histories", h["history_id"], h["property_id"], h.get("value"), rules["conditions"][h["property_id"]])
    for d in b.rows["specimen_dimensions"]:
        if d["value"] <= 0:
            b.flag("specimens", d["specimen_id"], "impossible_size", "Q3", f"{d['dimension']} is {d['value']}")
        elif d["dimension"] in rules["conditions"]:
            screen(b, "specimens", d["specimen_id"], d["dimension"], d["value"], rules["conditions"][d["dimension"]])
    check_strength(b, rules, mixes, tests)
    check_chemistry(b, rules)
    check_publications(b, rules)
    set_codes(b)


def check_strength(b, rules: dict, mixes: pd.DataFrame, tests: pd.DataFrame) -> None:
    fc = tests[(tests["property_id"] == "compressive_strength") & tests["value"].notna() & (tests["statistic"] != "individual")]
    same_test = ["mix_id", "size", "curing"]
    # Only one value per age: otherwise the comparison between ages is not clear.
    single = fc[~fc.duplicated(same_test + ["age_days"], keep=False)].sort_values("age_days")
    highest = single.groupby(same_test)["value"].cummax()
    for r, top in zip(single.itertuples(), highest):
        if r.value < (1 - rules["strength_drop_with_age"]) * top:
            b.flag("measurements", r.measurement_id, "strength_drops_with_age", "Q2",
                   f"{r.value:.4g} MPa at {r.age_days:g} days, but {top:.4g} MPa at an earlier age")
    limit = 1 + rules["same_inputs_different_strength"]
    for _, g in fc[fc.duplicated(same_test + ["age_days"], keep=False)].groupby(same_test + ["age_days"]):
        if g["value"].max() > limit * g["value"].min():
            for mid in g["measurement_id"]:
                b.flag("measurements", mid, "same_inputs_different_strength", "Q2",
                       f"{g['value'].min():.4g} to {g['value'].max():.4g} MPa for the same reported inputs")
    at28 = fc[fc["age_days"] == 28].assign(water_cm=lambda t: t["mix_id"].map(mixes["water_cm"])).dropna(subset=["water_cm"])
    at28["bin"] = pd.qcut(at28["water_cm"], rules["strength_outlier_groups"], duplicates="drop")
    logs = np.log(at28["value"])
    middle = logs.groupby(at28["bin"], observed=True).transform("median")
    spread = 1.4826 * (logs - middle).abs().groupby(at28["bin"], observed=True).transform("median")
    far = (logs - middle).abs() > rules["strength_outlier_mad"] * spread
    for r, mid in zip(at28[far].itertuples(), np.exp(middle[far])):
        b.flag("measurements", r.measurement_id, "strength_far_from_similar_concretes", "Q2",
               f"{r.value:.4g} MPa at 28 days. Median for a similar water/cm: {mid:.4g} MPa")


def check_chemistry(b, rules: dict) -> None:
    classes = {m["material_id"]: m["class_id"] for m in b.rows["materials"]}
    owner = {s["specimen_id"]: s["material_id"] for s in b.rows["specimens"] if s["kind"] == "material"}
    values: dict[tuple, dict] = {}
    for m in b.rows["measurements"]:                       # one group per composition column of the source
        if m["measurement_id"].startswith("DB002-X-") and m["value"] is not None and not m["limit_sign"]:
            column = re.match(r"(.*-[A-Z]+)\d+$", m["measurement_id"]).group(1)
            values.setdefault((owner[m["specimen_id"]], column), {})[m["property_id"]] = m
    for (material, _), v in values.items():
        oxides = [m["value"] for p, m in v.items() if p in OXIDES]
        total = sum(oxides) + (v["loss_on_ignition"]["value"] if "loss_on_ignition" in v else 0)
        if len(oxides) >= 5 and outside(total, rules["composition_sum"]):
            b.flag("materials", material, "composition_sum", "Q2", f"Oxides and loss on ignition add up to {total:.1f}%")
        for r in rules["chemistry"]:
            if classes[material] == r["class"] and r["property"] in v:
                x = v[r["property"]]
                if x["value"] > r.get("max", np.inf) or x["value"] < r.get("min", -np.inf):
                    b.flag("measurements", x["measurement_id"], "chemistry_does_not_fit_material", r["code"], f"{x['value']:g}%: {r['why']}")


def check_publications(b, rules: dict) -> None:
    modelling = {d.lower() for d in rules["modelling_publications"]}
    for p in b.rows["publications"]:
        if p.get("doi") in modelling:
            b.flag("publications", p["publication_id"], "modelling_publication", "Q2", "The title announces a prediction model. The data may come from other papers")
        if not p.get("doi"):
            b.flag("publications", p["publication_id"], "doi_missing", "Q2", "No DOI in the source file")
        in_doi = re.search(r"\.((?:19|20)\d\d)\.\d", p.get("doi") or "")
        if in_doi and p.get("year") and abs(int(in_doi[1]) - p["year"]) > 1:
            b.flag("publications", p["publication_id"], "year_differs_from_doi", "Q2", f"Year {p['year']} in the source, {in_doi[1]} in the DOI")


def set_codes(b) -> None:
    """Q1 when no check raised a flag. Otherwise the most serious flag."""
    worst: dict[str, str] = {}
    for f in b.rows["quality_flags"]:
        if f["target_table"] == "measurements":
            worst[f["target_id"]] = max(worst.get(f["target_id"], "Q1"), f["quality_code"])
    for m in b.rows["measurements"]:
        has_result = m["value"] is not None or m["value_text"] is not None
        m["quality_code"] = worst.get(m["measurement_id"], "Q1" if has_result else "Q0")
