"""Read-only views of the four source files for the Step 1 audit.

These are screening tables, not the harmonized database. Every row keeps `file`, `sheet` and
`source_row`, so it can be found in the original file. `cm` means cementitious materials:
cement, slag (GGBFS), fly ash, silica fume, metakaolin or calcined clay, rice husk ash and nano-silica.
Limestone, quartz, glass powder, other fillers and other slags are not counted.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string

PSI_TO_MPA = 0.006894757293168

# Column names confirmed by comparing the unlabelled Stevens files with each other and with
# Tables 1 to 4 of doi:10.1016/j.resconrec.2022.106741. The order is NOT the same in all files.
_COMMON = ["cement", "cement_grade", "fly_ash", "slag", "silica_fume", "metakaolin", "nano_silica", "limestone"]
_END = ["water", "sp", "fiber_volume", "fiber_aspect"]
_ORDER_A = _COMMON + ["quartz", "sand", "max_agg"] + _END
_ORDER_B = _COMMON + ["sand", "max_agg", "quartz"] + _END
STEVENS = {
    "Compressive strength": _ORDER_A + ["size", "result"],
    "Flexural strength": _ORDER_B + ["size", "result"],
    "Mini-slump spread": _ORDER_B + ["result"],
    "Porosity": _ORDER_B + ["result"],
}


def raw(root: Path, folder: str, name: str) -> Path:
    return root / "data" / "raw" / folder / "original" / name


def load_rice(root: Path) -> pd.DataFrame:
    path = raw(root, "DB001_Rice", "blended_cement_concrete_database.csv")
    df = pd.read_csv(path, encoding="utf-8-sig")
    df.columns = ["cement", "slag", "fly_ash", "silica_fume", "calcined_clay", "limestone", "water", "sp",
                  "coarse", "sand", "age", "strength", "temperature", "humidity", "aspect", "volume", "doi"]
    df.insert(0, "source_row", np.arange(len(df)) + 2)
    df["cm"] = df[["cement", "slag", "fly_ash", "silica_fume", "calcined_clay"]].sum(axis=1)
    return df.assign(file=path.name, sheet="(csv)")


def load_stevens(root: Path) -> pd.DataFrame:
    """All four files stacked. Quantities are ratios to cementitious materials."""
    parts = []
    for prop, columns in STEVENS.items():
        path = raw(root, "DB003_Stevens_UHPC", f"{prop}.xlsx")
        df = pd.read_excel(path, header=None, skiprows=2)
        df.columns = columns
        df.insert(0, "source_row", df.index + 3)
        parts.append(df.assign(property=prop, file=path.name, sheet=prop))
    return pd.concat(parts, ignore_index=True)


_UNSW = dict(cement="B", silica_fume="E", fly_ash="F", limestone="H", quartz="I", glass="J", rice_husk_ash="K",
             metakaolin="L", slag="M", other_slag="N", nano_caco3="P", nano_al2o3="Q", nano_tio2="R", nano_silica="S",
             filler="T", sand="V", fiber="Z", fiber_2="AF", water="AK", sp="AM", temperature="AO",
             fc_1="AW", fc_3="AX", fc_7="AY", fc_14="AZ", fc_21="BA", fc_28="BB", fc_56="BC", fc_90="BD")


def load_unsw(root: Path) -> pd.DataFrame:
    """Main sheet. Publications are taken from the merged cells of columns CL and CN."""
    path = raw(root, "DB002_UNSW_UHPC", "UHPC Dataset  (Version-2).xlsx")
    if not path.exists():
        path = raw(root, "DB002_UNSW_UHPC", "UHPC Dataset (Version-2).xlsx")
    ws = load_workbook(path, data_only=True).worksheets[1]
    rows = [r for r in ws.iter_rows(min_row=4, max_row=2191, max_col=92, values_only=True)]

    def column(letter: str) -> list:
        return [r[column_index_from_string(letter) - 1] for r in rows]

    df = pd.DataFrame({k: pd.to_numeric(pd.Series(column(v)), errors="coerce") for k, v in _UNSW.items()})
    df.insert(0, "source_row", np.arange(len(df)) + 4)
    df["mix_label"] = column("A")
    df["fiber_type"], df["fiber_2_type"] = column("Y"), column("AE")
    # Each publication is written once, on its first row. In the file, its merged block runs to the next one.
    df["reference"] = pd.Series(column("CN")).ffill()
    df["citation"] = pd.Series(column("CL")).ffill()
    df["doi"] = df["citation"].str.extract(r"(10\.\d{4,9}/\S+)")[0].str.rstrip(".,").str.lower()
    df["cm"] = df[["cement", "slag", "fly_ash", "silica_fume", "metakaolin", "rice_husk_ash", "nano_silica"]].sum(axis=1)
    return df.assign(file=path.name, sheet=ws.title)


def load_boxcrete(root: Path) -> pd.DataFrame:
    path = raw(root, "DB004_Meta_BOxCrete", "boxcrete_data.csv")
    df = pd.read_csv(path)
    df.columns = ["mix_label", "material_set", "cement", "fly_ash", "slag", "water", "sp", "sand", "coarse",
                  "temperature", "age", "gwp", "psi_1", "psi_2", "psi_3", "psi_mean", "psi_std", "n", "slump_in"]
    df.insert(0, "source_row", np.arange(len(df)) + 2)
    df["cm"] = df[["cement", "fly_ash", "slag"]].sum(axis=1)
    df["strength"] = df["psi_mean"] * PSI_TO_MPA
    return df.assign(file=path.name, sheet="(csv)")
