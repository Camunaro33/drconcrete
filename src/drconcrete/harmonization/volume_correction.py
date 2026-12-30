"""Volume of a mixture from its quantities, and an optional factor that brings it to 1 m3."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import yaml

# Dosage columns of each source, and columns also expressed per m3 of concrete.
QUANTITIES = {
    "DB001": ["cement", "slag", "fly_ash", "silica_fume", "calcined_clay", "limestone", "water", "sp", "coarse", "sand"],
    "DB002": ["cement", "silica_fume", "fly_ash", "limestone", "quartz", "glass", "rice_husk_ash", "metakaolin", "slag",
              "other_slag", "nano_caco3", "nano_al2o3", "nano_tio2", "nano_silica", "filler", "sand", "fiber",
              "fiber_2", "water", "sp"],
    "DB004": ["cement", "fly_ash", "slag", "water", "sp", "sand", "coarse"],
}
PER_M3 = {"DB004": ["gwp"]}
# Without these values the volume would be wrong, so the check is not done.
REQUIRED = {"DB001": ["coarse", "sand"], "DB002": ["sand", "sp"], "DB004": ["coarse", "sand"]}


def load_settings(root: Path) -> dict:
    return yaml.safe_load((root / "config" / "volume_correction.yml").read_text(encoding="utf-8"))


def fiber_family(name) -> str:
    text = str(name or "").lower()
    if "pva" in text:
        return "fiber_pva"
    if text.strip().startswith("pe") or "polyethylene" in text:
        return "fiber_pe"
    if any(k in text for k in ("pp", "carbon", "glass", "cellulose", "wollast", "mineral")):
        return "fiber_other"
    return "fiber_steel"


def mixture_volume(df: pd.DataFrame, source_id: str, settings: dict) -> pd.Series:
    """Volume in m3 per nominal m3. Empty when a required quantity is missing."""
    density = settings["densities"]
    volume = pd.Series(0.0, index=df.index)
    for column in QUANTITIES[source_id]:
        if column in ("fiber", "fiber_2"):
            rho = df[f"{column}_type"].map(lambda t: density[fiber_family(t)])
        else:
            rho = density[column]
        volume += pd.to_numeric(df[column]).fillna(0) / rho
    volume = volume / (1 - settings["air_content_percent"] / 100)
    return volume.where(df[REQUIRED[source_id]].notna().all(axis=1))


def add_volume_check(df: pd.DataFrame, source_id: str, settings: dict) -> pd.DataFrame:
    """Add volume_m3, volume_factor and volume_corrected. Originals stay in *_original columns."""
    out = df.copy()
    rule = settings["correction"]
    if rule["apply_to"] not in ("above_1m3", "all"):
        raise ValueError("apply_to must be above_1m3 or all")
    out["volume_m3"] = mixture_volume(df, source_id, settings)
    affected = out["volume_m3"] > 1 + rule["tolerance"]
    if rule["apply_to"] == "all":
        affected |= out["volume_m3"] < 1 - rule["tolerance"]
    out["volume_factor"] = np.where(affected, 1 / out["volume_m3"], 1.0)
    active = bool(rule["enabled"]) and source_id in rule["sources"]
    out["volume_corrected"] = affected & active
    if active:
        for column in QUANTITIES[source_id] + PER_M3.get(source_id, []):
            out[f"{column}_original"] = df[column]
            out[column] = df[column] * out["volume_factor"]
        if "cm" in out:
            out["cm"] = df["cm"] * out["volume_factor"]
    return out
