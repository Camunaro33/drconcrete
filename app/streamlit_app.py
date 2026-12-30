"""DrConcrete | Concrete Intelligence Platform. Local application, reads the database only.

Start it with scripts/run_app.py (F5 in Spyder).
"""
import hmac
import json
import sys
import time
from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from drconcrete import __version__  # noqa: E402
from drconcrete.analytics import queries as q  # noqa: E402
from drconcrete.database.locate import database_path, is_protected  # noqa: E402
from drconcrete.harmonization.volume_correction import load_settings  # noqa: E402
from drconcrete.validation.reviews import DUPLICATES, QUALITY, latest, load_reviews, pair_key, save_review  # noqa: E402
from drconcrete.visualization import charts  # noqa: E402

PROTECTED = is_protected(ROOT)
CODES = {"Q0": "not evaluated", "Q1": "passed the automatic checks", "Q2": "to review", "Q3": "significant inconsistency", "Q4": "unusable", "Q5": "checked against the publication"}
AXES = {"water_cementitious_ratio": "Water / cementitious materials", "cement_content": "Cement (kg/m³)", "cementitious_content": "Cement and SCM (kg/m³)",
        "scm_content": "SCM, total (kg/m³)", **{c: f"{n[0].upper() + n[1:]} (kg/m³)" for c, n in q.SCM_CONTENT.items()},
        "scm_percent": "SCM (% of cementitious materials)", "silica_fume_percent": "Silica fume (% of cementitious materials)", "fiber_volume_total": "Fibers (% by volume)",
        "superplasticizer_percent": "Superplasticizer (% of cementitious materials)", "paste_volume": "Paste volume (m³/m³, assumed densities)",
        "absolute_volume": "Total volume (m³/m³, assumed densities)", "age_days": "Age (days, log scale)", "curing_temperature": "Curing temperature (°C)"}
CHEMISTRY = "Chemical composition of a material (UNSW)"
GROUPS = {"source": "source", "scm_type": "SCM type", "sp_type": "superplasticizer type", "binder": "binder", "fiber_type": "fiber type", "uhpc_fhwa": "uhpc fhwa",
          "publication": "publication", "mixture_quality": "mixture quality"}
st.set_page_config(page_title="DrConcrete", page_icon="🧱", layout="wide")
TERMS = yaml.safe_load((ROOT / "config" / "disclaimer.yml").read_text(encoding="utf-8"))


def secret(name):
    """A setting kept by the online service, never in the repository."""
    try:
        return str(st.secrets.get(name, ""))
    except FileNotFoundError:
        return ""


def start_page():
    """Nothing else is shown until the conditions are accepted. Asked again in each new session."""
    st.title("DrConcrete | Concrete Intelligence Platform")
    language = st.radio("Language", ["English", "Français"], horizontal=True, label_visibility="collapsed", key="language")
    text = TERMS[language]
    st.markdown(f"#### {TERMS['identity']}\nVersion {__version__}. {text['purpose']}")
    with st.container(border=True):
        for point in text["points"]:
            st.markdown(point)
    if PROTECTED and (len(secret("TEAM_PASSWORD")) < 12 or not secret("DATABASE_KEY")):
        st.error("This copy is locked. TEAM_PASSWORD (at least 12 characters) and DATABASE_KEY must be set in the secrets of the application.")
        return
    typed = st.text_input(text["password"], type="password", key="password") if PROTECTED else ""
    accepted = st.checkbox(text["accept"], key="accept_box")
    if st.button(text["start"], type="primary", disabled=not accepted, key="start"):
        if PROTECTED and not hmac.compare_digest(typed.encode(), secret("TEAM_PASSWORD").encode()):
            time.sleep(2)                                        # slows down guessing
            st.error(text["wrong"])
            return
        st.session_state["accepted"] = True
        st.rerun()


if not st.session_state.get("accepted"):
    start_page()
    st.stop()
try:
    DB, ONLINE = database_path(ROOT, secret("DATABASE_KEY") if PROTECTED else None)
except ValueError as wrong_key:
    st.error(f"{wrong_key}. Check DATABASE_KEY in the secrets of the application.")
    st.stop()
if DB is None:
    st.error("The database does not exist yet. Run scripts/build_database.py first.")
    st.stop()
STAMP = DB.stat().st_mtime                       # a rebuilt database is read again


@st.cache_resource(show_spinner="Reading the database")      # shared by all users, never modified
def read(stamp):
    return q.mixtures(DB), q.results(DB)


@st.cache_resource(show_spinner="Preparing the mixtures", max_entries=3)
def load(stamp, enabled, rule):
    mixes, tests = read(stamp)
    mixes = q.correct_volume(mixes, enabled, {"correction": json.loads(rule)})
    return mixes, q.correct_results(tests.merge(mixes, on="mix_id", how="left"))


@st.cache_data
def repeats(stamp):
    return q.repeated_in_unsw(DB)


@st.cache_resource
def chemistry(stamp):
    table = q.chemistry(DB)
    return table, q.one_composition(table)


@st.cache_data
def sql(stamp, text):
    return q.query(DB, text)


def pretty(name):
    return str(name).replace("_", " ")


def link(doi):
    return f"https://doi.org/{doi}" if isinstance(doi, str) and doi.startswith("10.") else None


PAGES = ["Overview", "Sources", "Mixtures", "Charts", "Traceability", "Quality", "Export"]
if ONLINE:                                       # no export and no download buttons. Users can still copy what they see
    PAGES.remove("Export")
    st.html('<style>[data-testid="stElementToolbar"] {display: none !important;}'
            '.modebar-btn[data-title*="ownload"] {display: none !important;}</style>')
st.sidebar.title(f"DrConcrete v{__version__}")
st.sidebar.caption("Concrete Intelligence Platform" + (", online copy (read-only)" if ONLINE else "") + f"  \n{TERMS['identity']}  \n{TERMS['purpose']}")
page = st.sidebar.radio("Page", PAGES, key="page")
VOLUME = load_settings(ROOT)
CORRECT = st.sidebar.toggle("Correct quantities to 1 m³", value=bool(VOLUME["correction"]["enabled"]), key="correct",
                            help="Multiplies the quantities of a mixture by one factor, so that their volumes add up to 1 m³. Ratios and test results do not change, "
                                 "except the carbon footprint per m³. The densities are assumed (config/volume_correction.yml). The database always keeps the reported values.")
if CORRECT:
    SCOPE = st.sidebar.radio("Apply to", ["above_1m3", "all"], index=["above_1m3", "all"].index(VOLUME["correction"]["apply_to"]), key="correct_scope",
                             format_func={"above_1m3": "mixtures above 1 m³", "all": "all mixtures"}.get)
    VOLUME["correction"]["apply_to"] = SCOPE
mixes, tests = load(STAMP, CORRECT, json.dumps(VOLUME["correction"]))


REPEATS = repeats(STAMP)
HIDDEN_NOTE = f"{len(REPEATS)} Stevens results that repeat UNSW are hidden"


def correction_note(table):
    """Say on screen when the quantities are not the reported ones."""
    if CORRECT:
        one = table.drop_duplicates("mix_id")
        st.warning(f"**1 m³ correction ON.** Quantities of {one['volume_corrected'].sum():,} of {len(one):,} mixtures are corrected with assumed densities. "
                   f"{one['volume_as_reported'].isna().sum():,} cannot be checked, because they have ratios only (Stevens) or a missing quantity.")


# ---------- Filters shared by Mixtures, Charts and Export ----------
def between(table, column, label, step):
    known = table[column].dropna()
    if known.empty:
        return pd.Series(True, index=table.index), None
    low, high = float(known.min()), float(known.max())
    a, b = st.columns(2)
    lo = a.number_input(f"{label}, from", value=None, placeholder=f"{low:.4g}", step=step, key=f"lo_{column}")
    hi = b.number_input("to", value=None, placeholder=f"{high:.4g}", step=step, key=f"hi_{column}")
    keep = pd.Series(True, index=table.index)
    if lo is not None:
        keep &= table[column] >= lo
    if hi is not None:
        keep &= table[column] <= hi
    return keep, None if lo is None and hi is None else f"{label}: {'' if lo is None else lo} to {'' if hi is None else hi}"


def filters(table):
    """Filter test results. Rows with a missing value are dropped only when that filter is used."""
    keep, used = pd.Series(True, index=table.index), []
    with st.sidebar:
        st.header("Filters")
        if st.toggle("Hide Stevens repeats of UNSW", value=True, key="hide_repeats",
                     help=f"{len(REPEATS)} Stevens results have the same ratios, fibers and values as a UNSW result, so they are probably the same test. UNSW is kept because it gives the "
                          "publication. Nothing is deleted. To keep a pair, mark it as not a duplicate on the Quality page and build the database again."):
            keep &= ~table["measurement_id"].isin(REPEATS)
            used.append(HIDDEN_NOTE)
        for column, label in (("source", "Source"), ("binder", "Binder"), ("fiber_type", "Fibers"), ("sp_type", "Superplasticizer type")):
            chosen = st.multiselect(label, sorted(table[column].dropna().unique()), key=f"f_{column}")
            if chosen:
                keep &= table[column].isin(chosen)
                used.append(f"{label}: {', '.join(chosen)}")
        chosen = st.multiselect("Contains SCM", list(q.SCM_CONTENT.values()), key="f_scm", help="Mixtures with at least one of these SCMs, alone or in a blend")
        if chosen:
            words = [k.replace("_", " ") for k, name in q.SCM.items() if name in chosen]
            keep &= table["binder"].str.removeprefix("cement + ").str.split(" + ", regex=False).map(lambda parts: any(w in parts for w in words))
            used.append(f"Contains SCM: {', '.join(chosen)}")
        kind = st.selectbox("Concrete type", ["All", "UHPC (FHWA: > 150 MPa, w/cm < 0.25)", "UHPC (relaxed: > 120 MPa, w/cm < 0.25)", "Not UHPC (FHWA)", "Fiber reinforced"], key="f_kind",
                            help="Assigned by DrConcrete from 28-day strength and water content. The tensile condition of the FHWA definition is not checked.")
        rule = {"UHPC (FHWA: > 150 MPa, w/cm < 0.25)": ("uhpc_fhwa", "met"), "UHPC (relaxed: > 120 MPa, w/cm < 0.25)": ("uhpc_relaxed", "met"),
                "Not UHPC (FHWA)": ("uhpc_fhwa", "not met"), "Fiber reinforced": ("fiber_reinforced", "met")}.get(kind)
        if rule:
            keep &= table[rule[0]] == rule[1]
            used.append(f"Concrete type: {kind}")
        with st.expander("Mix design"):
            for column, label, step in (("water_cementitious_ratio", "Water/cm", 0.01), ("cement_content", "Cement (kg/m³)", 10.0),
                                        ("scm_percent", "SCM (%)", 5.0), ("scm_content", "SCM (kg/m³)", 10.0), ("fiber_volume_total", "Fibers (%)", 0.5)):
                ok, text = between(table, column, label, step)
                keep &= ok
                used += [text] if text else []
        with st.expander("Test and curing"):
            for column, label, step in (("age_days", "Age (days)", 1.0), ("curing_temperature", "Curing (°C)", 5.0)):
                ok, text = between(table, column, label, step)
                keep &= ok
                used += [text] if text else []
            a, b = st.columns(2)
            lo, hi = a.number_input("Strength (MPa), from", value=None, step=5.0, key="lo_fc"), b.number_input("to", value=None, step=5.0, key="hi_fc")
            if lo is not None or hi is not None:
                fc = table[table["property_id"] == "compressive_strength"]
                fc = fc[(fc["value"] >= (lo or 0)) & (fc["value"] <= (hi if hi is not None else 1e9))]
                keep &= table["mix_id"].isin(fc["mix_id"]) & ((table["property_id"] != "compressive_strength") | table["measurement_id"].isin(fc["measurement_id"]))
                used.append(f"Compressive strength (MPa): {lo or 0} to {hi or ''}")
        with st.expander("Publication and quality"):
            text = st.text_input("DOI, title or reference contains", key="f_publication")
            if text:
                found = table["publication"].fillna("").str.contains(text, case=False, regex=False) | table["citation"].fillna("").str.contains(text, case=False, regex=False)
                keep &= found
                used.append(f"Publication contains: {text}")
            chosen = st.multiselect("Quality of the result", list(CODES), format_func=lambda c: f"{c} {CODES[c]}", key="f_quality")
            if chosen:
                keep &= table["quality_code"].isin(chosen)
                used.append(f"Quality of the result: {', '.join(chosen)}")
            chosen = st.multiselect("Quality of the mixture", list(CODES), format_func=lambda c: f"{c} {CODES[c]}", key="f_mix_quality")
            if chosen:
                keep &= table["mixture_quality"].isin(chosen)
                used.append(f"Quality of the mixture: {', '.join(chosen)}")
    return table[keep], used


# ---------- 1. Overview ----------
def overview():
    st.title("DrConcrete | Concrete Intelligence Platform")
    n = sql(STAMP, """SELECT (SELECT count(*) FROM data_sources) AS sources, (SELECT count(DISTINCT file_id || sheet || source_row) FROM provenance
                      WHERE target_table = 'mix_components') AS records, (SELECT count(*) FROM publications) AS publications,
                      (SELECT count(*) FROM materials) AS materials, (SELECT count(*) FROM duplicate_candidates WHERE decision = 'open') AS open,
                      (SELECT count(*) FROM duplicate_candidates WHERE decision = 'confirmed') AS confirmed""").iloc[0]
    results = tests[tests["value"].notna()]
    formulas = sql(STAMP, """SELECT count(*) AS n FROM (SELECT DISTINCT publication_id, source_version_id, string_agg(split_part(component_id, '-', -1) || '=' || coalesce(quantity::TEXT, '?'), ';' ORDER BY component_id) AS k
                             FROM mix_designs JOIN mix_components USING (mix_id) GROUP BY mix_id, publication_id, source_version_id)""").iloc[0]["n"]
    cards = [("Databases", n["sources"], None), ("Original records", n["records"], "Rows of the source tables"), ("Mixtures stored", len(mixes), "Rice rows with the same paper and quantities share a mixture. UNSW and Stevens keep one mixture per row"),
             ("Distinct formulations", formulas, "Different sets of quantities within the same publication. Duplicates between databases are not removed"),
             ("Test results", len(results), "Includes the three individual BOxCrete results and their mean"), ("Publications", n["publications"], "Stevens gives none"),
             ("Materials", n["materials"], "One per publication and description, not merged"), ("Possible duplicates", n["open"], f"Pairs to review. Confirmed: {int(n['confirmed'])}")]
    for start in (0, 4):
        for column, (label, value, note) in zip(st.columns(4), cards[start:start + 4]):
            column.metric(label, f"{int(value):,}", help=note)
    st.caption("Records are not independent concretes. The same mixture can have several ages, and the same test can be in two databases.")
    a, b = st.columns(2)
    a.subheader("Test results by property")
    counts = results["property_id"].value_counts()
    top = counts.head(10)
    top.index = [pretty(i) for i in top.index]
    a.plotly_chart(charts.bars(top, "results"), use_container_width=True)
    b.subheader("Quality of the results")
    quality = pd.crosstab(tests["source"], tests["quality_code"]).reindex(columns=list(CODES), fill_value=0)
    quality.columns = [f"{c} {CODES[c]}" for c in quality.columns]
    b.dataframe(quality.T, use_container_width=True)
    with st.expander("History of versions"):
        for entry in yaml.safe_load((ROOT / "config" / "versions.yml").read_text(encoding="utf-8")):
            st.markdown(f"**v{entry['version']}**, {entry['date']}\n" + "\n".join(f"- {change}" for change in entry["changes"]))
    with st.expander("Conditions of use"):
        for point in TERMS["English"]["points"]:
            st.markdown(point)
    b.caption("Q1 means that no automatic check raised a flag. It does not mean verified. No value has been checked against its publication unless it is Q5.")


# ---------- 2. Sources ----------
def sources():
    st.title("Sources")
    table = sql(STAMP, """SELECT s.source_id, s.name, s.publisher, s.landing_page, v.version, v.released_on, v.doi, v.licence, v.allows_commercial_use, v.source_version_id
                          FROM data_sources s JOIN source_versions v USING (source_id) ORDER BY 1""")
    choice = st.selectbox("Source", table["source_id"], format_func=lambda s: f"{q.NAMES[s]} ({s})", key="source_choice")
    r = table.set_index("source_id").loc[choice]
    st.subheader(r["name"])
    st.markdown(f"**Authors:** {r['publisher']}  \n**Version:** {r['version']}, {r['released_on']}  \n**Licence:** {r['licence']}  \n**Original:** [{r['doi'] or r['landing_page']}]({link(r['doi']) or r['landing_page']})")
    if not r["allows_commercial_use"]:
        st.warning("This licence does not allow commercial use.")
    mine = tests[(tests["source_id"] == choice) & tests["value"].notna()]
    a, b, c = st.columns(3)
    a.metric("Mixtures", f"{(mixes['source_id'] == choice).sum():,}")
    b.metric("Test results", f"{len(mine):,}")
    c.metric("Publications", f"{mixes.loc[mixes['source_id'] == choice, 'publication'].nunique():,}")
    st.subheader("Original files")
    st.dataframe(sql(STAMP, f"SELECT path, size_bytes, sha256 FROM source_files WHERE source_version_id = '{r['source_version_id']}'"), hide_index=True, use_container_width=True)
    st.subheader("Variables and completeness")
    st.dataframe(completeness(choice), hide_index=True, use_container_width=True)
    st.caption("Share of the mixtures or results of this source where the variable is known. An empty test usually means that it was not done.")
    st.subheader("Import")
    st.dataframe(sql(STAMP, "SELECT import_run_id, started_at, status FROM import_runs"), hide_index=True)
    log = ROOT / "logs" / "import.log"
    if log.exists():
        with st.expander("Import history"):
            st.code("\n".join(log.read_text(encoding="utf-8").splitlines()[-40:]))


def completeness(source):
    m, t = mixes[mixes["source_id"] == source], tests[(tests["source_id"] == source) & tests["value"].notna()]
    rows = [("Mixture", pretty(c), int(m[c].notna().sum()), 100 * m[c].notna().mean()) for c in ["original_label", "publication", *q.DESCRIPTORS]]
    rows += [("Test result", label, int(t[c].notna().sum()), 100 * t[c].notna().mean()) for c, label in
             (("age_days", "age"), ("size", "specimen size"), ("shape", "specimen shape"), ("standard", "test standard"), ("curing", "curing method"), ("curing_temperature", "curing temperature"), ("curing_humidity", "curing humidity"))]
    rows += [("Mixtures tested for", pretty(p), n, 100 * n / len(m)) for p, n in t.groupby("property_id")["mix_id"].nunique().sort_values(ascending=False).items()]
    return pd.DataFrame(rows, columns=["Type", "Variable", "Known", "Known (%)"]).round(1)


# ---------- 3. Mixtures ----------
def mixture_page():
    st.title("Mixtures")
    chosen, used = filters(tests)
    st.caption("Filters: " + ("; ".join(used) or "none"))
    untested = ~mixes["mix_id"].isin(tests["mix_id"])           # two mixtures have no test result
    fc = chosen[(chosen["property_id"] == "compressive_strength") & (chosen["statistic"] != "individual")].groupby("mix_id")["value"].max()
    table = (mixes[mixes["mix_id"].isin(chosen["mix_id"]) | (untested if set(used) <= {HIDDEN_NOTE} else False)]).assign(strength=lambda t: t["mix_id"].map(fc))
    st.write(f"**{len(table):,} mixtures**, {chosen['value'].notna().sum():,} results")
    correction_note(table)
    if table.empty:
        return
    show = ["mix_id", "source", "original_label", "strength", "water_cementitious_ratio", "cement_content", "binder", "sp_type", "fiber_type", "fiber_volume_total", *(["volume_as_reported", "volume_factor"] if CORRECT else []), "mixture_quality", "publication"]
    st.caption("Click the box on the left of a row to see the mixture.")
    event = st.dataframe(table[show].round(3), hide_index=True, use_container_width=True, height=330, on_select="rerun", selection_mode="single-row", key="mix_table",
                         column_config={"strength": st.column_config.NumberColumn("highest strength (MPa)"), "water_cementitious_ratio": "water/cm", "cement_content": "cement (kg/m³)",
                                        "fiber_volume_total": "fibers (%)", "mix_id": "mixture", "original_label": "name in source", "mixture_quality": "quality", "fiber_type": "fibers", "sp_type": "superplasticizer",
                                        "volume_as_reported": "reported volume (m³)", "volume_factor": "factor"})
    rows = [i for i in event.selection.rows if i < len(table)] if event else []
    mix = table.iloc[rows[0] if rows else 0]
    st.divider()
    st.subheader(f"{mix['mix_id']}" + (f", {mix['original_label']}" if mix["original_label"] else ""))
    where = f"[{mix['publication']}]({link(mix['doi'])})" if link(mix["doi"]) else mix["publication"] or "publication not reported"
    st.markdown(f"{mix['source']}, {where}" + (f"  \n{mix['citation']}" if isinstance(mix["citation"], str) else ""))
    a, b = st.columns([3, 2])
    parts = q.composition(DB, mix["mix_id"])
    zero = parts["quantity"] == 0
    if mix["volume_corrected"]:
        scaled = parts["basis"] == "per_m3"
        parts.insert(4, "as_reported", parts["quantity"])
        for column in ("quantity", "fiber_volume_percent"):
            parts.loc[scaled, column] = parts[column] * mix["volume_factor"]
        a.markdown(f"**Mix proportions, corrected to 1 m³** (reported volume {mix['volume_as_reported']:.3f} m³, factor {mix['volume_factor']:.4f})")
    else:
        a.markdown("**Mix proportions, as reported**")
    a.dataframe(parts[~zero].drop(columns="component_id").dropna(axis=1, how="all"), hide_index=True, use_container_width=True)
    if zero.any():
        a.caption("Reported as zero: " + ", ".join(parts.loc[zero, "material"]))
    b.markdown("**Calculated descriptors**")
    known = mix[q.DESCRIPTORS].dropna().astype(float)
    b.dataframe(pd.DataFrame({"descriptor": [pretty(i) for i in known.index], "value": known.round(3).to_numpy()}), hide_index=True, use_container_width=True)
    b.caption("Volumes use the assumed densities of config/volume_correction.yml.")
    chemical = chemistry(STAMP)[0]
    chemical = chemical[chemical["mix_id"] == mix["mix_id"]]
    st.markdown("**Chemical composition of the materials**")
    if chemical.empty:
        st.caption("Not available for this mixture. Only UNSW gives compositions, and some could not be linked to one material.")
    else:
        wide = chemical.assign(name=chemical["group"] + ": " + chemical["material"].fillna("no name")).groupby(["name", "constituent"])["value"].agg(lambda v: " or ".join(f"{x:.4g}" for x in v.unique())).unstack()
        first = [c for c in ("SiO2", "CaO", "Al2O3", "Fe2O3", "MgO", "SO3", "K2O", "Na2O") if c in wide]
        st.dataframe(wide[first + [c for c in wide if c not in first]].fillna("").rename_axis("material (values in %)"), use_container_width=True)
        for flag in chemical["flag"].dropna().unique():
            st.warning(f"To review: {flag}")
        st.caption("Empty means not reported. DrConcrete linked the composition to the material because the publication uses only one possible material.")
        with st.expander("Original cells of the compositions"):
            st.dataframe(chemical[["group", "constituent", "value", "unit", "quality_code", "sheet", "row", "column", "measurement_id"]], hide_index=True, use_container_width=True)
    st.markdown("**Test results**")
    mine = tests[tests["mix_id"] == mix["mix_id"]].sort_values(["property_id", "age_days"])
    st.dataframe(mine[["measurement_id", "property_id", "value", "unit", "age_days", "statistic", "size", "standard", "curing", "curing_temperature", "quality_code", "missing_code"]].dropna(axis=1, how="all"),
                 hide_index=True, use_container_width=True)
    notes = sql(STAMP, f"SELECT quality_code, rule, message FROM quality_flags WHERE target_id = '{mix['mix_id']}' OR starts_with(target_id, '{mix['mix_id']}-')")
    if len(notes):
        st.markdown("**Flags on the mixture**")
        st.dataframe(notes, hide_index=True, use_container_width=True)


# ---------- 4. Charts ----------
def pick_chemistry(table):
    """Two menus, then one value per mixture. Returns the values and the title of the axis."""
    known = chemistry(STAMP)[1]
    known = known[known["mix_id"].isin(table["mix_id"])]
    if known.empty:
        return None, None
    a, b = st.columns(2)
    size = known.groupby("group")["mix_id"].nunique().sort_values(ascending=False)
    group = a.selectbox("Material", size.index, format_func=lambda g: f"{g} ({size[g]:,} mixtures)", key="chart_material")
    known = known[known["group"] == group]
    count = known["constituent"].value_counts()
    part = b.selectbox("Constituent", count.index, format_func=lambda c: f"{c} ({count[c]:,} mixtures)", key=f"chart_constituent_{group}")
    st.caption("Compositions come from UNSW only, and one composition is shared by all the mixtures of a publication that use the material. Values that are impossible for the material, "
               "or reported several times with different numbers, are not shown.")
    known = known[known["constituent"] == part]
    review = known["quality_code"] == "Q2"
    if review.any() and st.checkbox(f"Hide the values to review: {', '.join(f'{v:.4g}%' for v in sorted(known.loc[review, 'value'].unique()))}", value=True, key="chart_hide_review"):
        known = known[~review]
    return table["mix_id"].map(known.set_index("mix_id")["value"]), f"{part} in {group} (%)"


def property_chart(chosen):
    """One property against another, for the same mixture."""
    counts = chosen["property_id"].value_counts()
    names = {p: f"{pretty(p).capitalize()} ({u})" for p, u in chosen.groupby("property_id")["unit"].first().items()}
    in_mix = chosen[["mix_id", "property_id"]].drop_duplicates()
    a, b, c, d = st.columns(4)
    options = list(counts.index)
    y = a.selectbox("Vertical axis", options, index=options.index("flexural_strength") if "flexural_strength" in options else 0, format_func=names.get, key="pair_y")
    shared = in_mix[in_mix["mix_id"].isin(in_mix.loc[in_mix["property_id"] == y, "mix_id"]) & (in_mix["property_id"] != y)]["property_id"].value_counts()
    if shared.empty:
        st.info("No mixture has this property together with another one. Rice gives only compressive strength, and Stevens gives each property in a separate file, without a common mixture. "
                "If you used the Age filter, clear it: most of the other properties have no age in the source. Use the Age menu of this chart instead.")
        return
    x = b.selectbox("Horizontal axis", shared.index, format_func=lambda p: f"{names[p]}, {shared[p]:,} mixtures", key=f"pair_x_{y}")
    t = q.pairs(chosen, x, y)
    ages = t["pair_age"].value_counts()
    if len(ages):
        choices = ["All"] + sorted(ages.index)
        age = c.selectbox("Age", choices, index=choices.index(28) if 28 in choices else 0, format_func=lambda k: k if k == "All" else f"{k:g} days ({ages[k]:,})", key=f"pair_age_{x}_{y}")
        t = t if age == "All" else t[t["pair_age"] == age]
    group = d.selectbox("Color", list(GROUPS), format_func=GROUPS.get, key="pair_color")
    if t.empty:
        st.info("There is no pair at the same age.")
        return
    t = t.assign(age_days=t["pair_age"])
    if group == "scm_type":
        figure = charts.scm_scatter(t, "value_x", "value", names[x], names[y])
    else:
        figure = charts.scatter(t, "value_x", "value", names[x], names[y], group)
    st.plotly_chart(figure, use_container_width=True)
    unknown = int((~t["same_age_known"]).sum())
    missing = f" In {unknown:,} pairs the age of one or both tests is not reported, so the two tests may have different ages." if unknown else ""
    st.caption(f"{len(t):,} pairs from {t['mix_id'].nunique():,} mixtures and {t['publication'].nunique():,} publications. Both values belong to the same mixture.{missing} "
               "Rice gives only compressive strength, and Stevens has no common mixture between its properties, so they have no pairs. A trend is not proof of a cause.")
    if not ONLINE:
        with st.expander("Data of this chart"):
            st.dataframe(t[["measurement_id", "source", "publication", "value_x", "value", "age_days", "same_age_known", "quality_code"]].rename(columns={"value_x": names[x], "value": names[y]}),
                         hide_index=True, use_container_width=True)


def chart_page():
    st.title("Charts")
    chosen, used = filters(tests)
    chosen = chosen[chosen["value"].notna()]
    st.caption("Filters: " + ("; ".join(used) or "none"))
    correction_note(chosen)
    kind = st.selectbox("Chart", ["Two variables", "Property against property", "Strength and age of one publication", "Distribution", "Results by publication", "Material use", "Correlations", "Missing data"], key="chart_kind")
    chosen = chosen[chosen["statistic"] != "individual"]
    if chosen.empty:
        st.info("No result matches the filters.")
        return
    if kind == "Property against property":
        property_chart(chosen)
        return
    if kind in ("Two variables", "Distribution", "Correlations"):
        counts = chosen["property_id"].value_counts()
        a, b, c, d = st.columns(4)
        prop = a.selectbox("Property", counts.index, format_func=lambda p: f"{pretty(p)} ({counts[p]:,})", key="chart_property")
        chosen = chosen[chosen["property_id"] == prop]
        ages = chosen["age_days"].value_counts()
        age = b.selectbox("Age", ["All"] + sorted(ages.index), index=0, format_func=lambda x: x if x == "All" else f"{x:g} days ({ages[x]:,})", key=f"chart_age_{prop}") if len(ages) else "All"
        if age != "All":
            chosen = chosen[chosen["age_days"] == age]
        label = f"{pretty(prop).capitalize()} ({chosen['unit'].iloc[0]})"
    if kind == "Two variables":
        x = c.selectbox("Horizontal axis", [*AXES, "chemistry"], format_func=lambda k: AXES.get(k, CHEMISTRY), key="chart_x")
        group = d.selectbox("Color", list(GROUPS), format_func=GROUPS.get, key="chart_color")
        x_title = AXES.get(x)
        if x == "chemistry":
            values, x_title = pick_chemistry(chosen)
            if values is None:
                st.info("No composition is known for these results.")
                return
            chosen = chosen.assign(chemistry=values)
        t = chosen.dropna(subset=[x])
        panels = group == "scm_type" and st.checkbox("One plot per SCM", key="chart_panels")
        if x in ("scm_content", *q.SCM_CONTENT) and st.checkbox("Hide mixtures with 0 kg/m³", key="chart_hide_zero"):
            t = t[t[x] > 0]
        if t.empty:
            st.info("There is no result to show for this variable.")
            return
        if group == "scm_type":
            st.plotly_chart(charts.scm_scatter(t, x, "value", x_title, label, log_x=x == "age_days", panels=panels), use_container_width=True)
            st.caption("The color is the SCM with the largest quantity. A filled marker means that it is the only SCM, an open marker that there are others. "
                       "Click a name in the legend to hide it, double-click to see it alone.")
        else:
            st.plotly_chart(charts.scatter(t, x, "value", x_title, label, group, log_x=x == "age_days"), use_container_width=True)
        unknown = chosen[x].isna()
        hidden = f" {unknown.sum():,} are not shown because the horizontal variable is not known" + (" (Stevens gives ratios, not kg/m³)." if (chosen.loc[unknown, "source_id"] == "DB003").any() and "kg/m³" in x_title else ".") if unknown.any() else ""
        st.caption(f"{len(t):,} results.{hidden} A trend is not proof of a cause: other variables also change, and a few papers can dominate.")
        if not ONLINE:
            with st.expander("Data of this chart"):
                st.dataframe(t[["measurement_id", "source", "publication", x, "value", "unit", "quality_code"]].rename(columns={x: pretty(x)}), hide_index=True, use_container_width=True)
    elif kind == "Strength and age of one publication":
        fc = chosen[(chosen["property_id"] == "compressive_strength") & chosen["publication"].notna()]
        several = fc.groupby("publication")["age_days"].nunique()
        options = several[several > 1].index
        if not len(options):
            st.info("No publication with several ages matches the filters.")
            return
        choice = st.selectbox("Publication", options, key="chart_publication")
        t = fc[fc["publication"] == choice].sort_values("age_days")
        figure = charts.go.Figure()
        for n, (mix, g) in enumerate(t.groupby("mix_id")):
            figure.add_trace(charts.go.Scatter(x=g["age_days"], y=g["value"], mode="lines+markers", line=dict(width=1.5, color="#2a78d6"), opacity=0.5, showlegend=False,
                                               hovertemplate=f"{mix}<br>%{{x}} days: %{{y:.4g}} MPa<extra></extra>"))
        charts.layout(figure, "Age (days, log scale)", "Compressive strength (MPa)", 500).update_xaxes(type="log")
        st.plotly_chart(figure, use_container_width=True)
        st.caption(f"One line per mixture, {t['mix_id'].nunique()} mixtures. Point at a line to see its name.")
    elif kind == "Distribution":
        column = c.selectbox("Variable", ["value", *AXES, "chemistry"], format_func=lambda k: label if k == "value" else AXES.get(k, CHEMISTRY).replace(", log scale", ""), key="chart_distribution")
        title = label if column == "value" else AXES.get(column, "").replace(", log scale", "")
        if column == "chemistry":
            values, title = pick_chemistry(chosen)
            chosen = chosen.assign(chemistry=float("nan") if values is None else values)
        if chosen[column].notna().any():
            st.plotly_chart(charts.histograms(chosen, column, title), use_container_width=True)
            st.caption("The vertical scales differ between sources.")
        else:
            st.info("This variable is not known for these results.")
    elif kind == "Results by publication":
        counts = chosen["publication"].fillna("not reported").value_counts()
        st.plotly_chart(charts.bars(counts.head(20), "results"), use_container_width=True)
        st.caption(f"20 largest of {len(counts):,} publications.")
    elif kind == "Material use":
        m = mixes[mixes["mix_id"].isin(chosen["mix_id"])]
        a, b = st.columns(2)
        a.markdown("**Binder**")
        a.plotly_chart(charts.bars(m["binder"].value_counts().head(12), "mixtures"), use_container_width=True)
        b.markdown("**Fibers**")
        b.plotly_chart(charts.bars(m["fiber_type"].value_counts().head(12), "mixtures"), use_container_width=True)
        a.markdown("**Superplasticizer type**")
        a.plotly_chart(charts.bars(m["sp_type"].value_counts(), "mixtures"), use_container_width=True)
    elif kind == "Correlations":
        columns = {"value": label.split(" (")[0], "water_cementitious_ratio": "Water/cm", "cementitious_content": "Cement and SCM", "scm_percent": "SCM %", "silica_fume_percent": "Silica fume %",
                   "superplasticizer_percent": "SP %", "fiber_volume_total": "Fibers %", "age_days": "Age", "curing_temperature": "Curing °C"}
        t = chosen[list(columns)].rename(columns=columns)
        t = t.loc[:, t.nunique() > 1]
        matrix = t.corr(method="spearman", min_periods=30)
        st.plotly_chart(charts.heatmap(matrix, -1, 1, charts.DIVERGING, digits=2, height=560), use_container_width=True)
        st.caption("Spearman rank correlation, with at least 30 pairs. **Correlation is not causality.** Results from the same paper are not independent, and mixing databases can create false trends.")
    else:
        columns = {"publication": "Publication", "original_label": "Name", "water_cementitious_ratio": "Water/cm", "aggregate_content": "Aggregates", "fiber_volume_total": "Fibers", "age_days": "Age",
                   "size": "Size", "shape": "Shape", "standard": "Standard", "curing": "Curing method", "curing_temperature": "Curing °C", "curing_humidity": "Humidity"}
        matrix = 100 * chosen.groupby("source")[list(columns)].agg(lambda s: s.isna().mean()).rename(columns=columns)
        st.plotly_chart(charts.heatmap(matrix, 0, 100, charts.BLUES, unit="%", height=90 + 80 * len(matrix)), use_container_width=True)
        st.caption("Share of results where the information is missing. Stevens reports ratios, so aggregate content per m³ is not known. BOxCrete contains the authors' own tests, so it has no publication per result.")


# ---------- 5. Traceability ----------
def trace_page():
    st.title("Traceability")
    st.write("Find where a value comes from." + (" This page always shows the reported quantities, without the 1 m³ correction." if CORRECT else ""))
    a, b, c = st.columns(3)
    source = a.selectbox("Source", list(q.NAMES), format_func=q.NAMES.get, key="trace_source")
    what = b.selectbox("Type", ["Test result", "Ingredient quantity"], key="trace_type")
    t = tests[tests["source_id"] == source]
    if what == "Test result":
        props = t["property_id"].value_counts().index
        prop = c.selectbox("Property", props, format_func=pretty, key=f"trace_property_{source}")
        t = t[t["property_id"] == prop]
        text = st.text_input("Search by identifier, mixture, name or publication", key="trace_search")
        if text:
            hit = pd.concat([t[k].fillna("").str.contains(text, case=False, regex=False) for k in ("measurement_id", "mix_id", "original_label", "publication")], axis=1).any(axis=1)
            t = t[hit]
        ids = t["measurement_id"]
        labels = {r.measurement_id: f"{r.measurement_id}: {'no value' if pd.isna(r.value) else format(r.value, '.5g')} {r.unit}" + (f", {r.age_days:g} days" if pd.notna(r.age_days) else "") for r in t.head(2000).itertuples()}
        table = "measurements"
    else:
        names = mixes.loc[mixes["source_id"] == source]
        text = st.text_input("Search the mixture by identifier, name or publication", key="trace_search")
        if text:
            names = names[pd.concat([names[k].fillna("").str.contains(text, case=False, regex=False) for k in ("mix_id", "original_label", "publication")], axis=1).any(axis=1)]
        if names.empty:
            st.info("Nothing found.")
            return
        mix = c.selectbox("Mixture", names["mix_id"].head(2000), key=f"trace_mix_{source}")
        parts = q.composition(DB, mix)
        ids = parts["component_id"]
        labels = {r.component_id: f"{r.material}: {'not reported' if pd.isna(r.quantity) else format(r.quantity, '.5g')} {r.unit}" for r in parts.itertuples()}
        table = "mix_components"
    if not len(ids):
        st.info("Nothing found.")
        return
    if len(ids) > 2000:
        st.caption(f"The first 2,000 of {len(ids):,} are listed. Use the search to find the others.")
    target = st.selectbox("Value", list(labels), format_func=labels.get, key="trace_value")
    inspector(table, target)


def inspector(table, target):
    cells = q.trace(DB, table, target)
    first = cells[cells["field"].isin(["value", "quantity"])].iloc[0]
    if table == "measurements":
        r = q.query(DB, "SELECT value, value_text, unit_id AS unit, origin, quality_code, missing_code, canonical_id FROM measurements WHERE measurement_id = ?", [target]).iloc[0]
    else:
        r = q.query(DB, "SELECT quantity AS value, NULL AS value_text, unit_id AS unit, 'unknown' AS origin, NULL AS quality_code, missing_code, NULL AS canonical_id FROM mix_components WHERE component_id = ?", [target]).iloc[0]
    st.divider()
    a, b, c, d = st.columns(4)
    a.metric("Stored value", f"{r['value']:.6g} {r['unit']}" if pd.notna(r["value"]) else str(r["value_text"] or r["missing_code"]))
    b.metric("Original value", f"{'(empty)' if first['original_value'] is None else first['original_value']} {first['original_unit'] or ''}")
    c.metric("Quality", r["quality_code"] or "see mixture", help=CODES.get(r["quality_code"]))
    d.metric("Origin", pretty(r["origin"]), help="Measured, digitized, calculated by the source or estimated. Most sources do not say")
    doi = link(first["doi"])
    published = [str(first[k]) for k in ("publication_page", "publication_table", "publication_figure") if pd.notna(first[k])]
    st.markdown(f"""
| | |
|---|---|
| **Database** | {q.NAMES[first['source_id']]}, version {first['version']}, licence {first['licence']} |
| **File** | `{Path(first['file']).name}` |
| **Location** | sheet {first['sheet'].strip()}, row {first['row']}, column {first['column']} |
| **Publication** | {f"[{first['doi']}]({doi})" if doi else first['source_key'] or "not reported by the source"} |
| **Page, table or figure** | {", ".join(published) or "not given by the source"} |
| **Transformation** | {f"{first['transformation']}: `{first['formula']}`" if pd.notna(first['formula']) else "none"} |
| **File checksum (SHA-256)** | `{first['sha256']}` |
| **Import** | {first['import_run_id']}, {first['extraction_method']} |
""")
    if isinstance(first["citation"], str):
        st.caption(first["citation"])
    st.markdown("**Quality flags**")
    notes = q.flags(DB, target)
    if len(notes):
        st.dataframe(notes, hide_index=True, use_container_width=True)
    else:
        st.write("No flag.")
    st.markdown("**Possible duplicates**")
    pairs = q.duplicates_of(DB, target)
    if len(pairs):
        st.dataframe(pairs, hide_index=True, use_container_width=True)
    else:
        st.write("No candidate." + (" Duplicates are searched on mixtures and test results, not on single ingredients." if table != "measurements" else ""))
    if len(cells) > 1:
        with st.expander(f"All {len(cells)} original cells linked to this value"):
            st.dataframe(cells[["field", "relation", "original_value", "original_unit", "sheet", "row", "column"]], hide_index=True, use_container_width=True)
    if table == "measurements":
        review_form(table, target, QUALITY)


# ---------- 6. Quality ----------
def review_form(table, target, choices):
    if ONLINE:
        st.caption("Reviews are recorded in the local version of DrConcrete. This online copy is read-only.")
        return
    previous = latest(load_reviews(ROOT)).get((table, target))
    if previous:
        st.info(f"Saved decision: {previous['decision']}, by {previous['reviewer']}, {previous['decided_at'][:10]}. {previous['note']}")
    with st.expander("Record a review decision"):
        with st.form(f"review_{table}", clear_on_submit=False):
            who = st.text_input("Reviewer", key=f"who_{table}")
            decision = st.selectbox("Decision", list(choices), key=f"decision_{table}")
            note = st.text_input("Reason, or page, table or figure of the publication", key=f"note_{table}")
            if st.form_submit_button("Save the decision"):
                try:
                    save_review(ROOT, who, table, target, decision, note)
                    st.success("Saved in data/review/decisions.csv. It is applied to the database at the next build.")
                except ValueError as error:
                    st.error(str(error))
    st.caption("A review never changes the original data or the imported value.")


def quality_page():
    st.title("Data quality")
    flagged, repeats, missing, references, questions, saved = st.tabs(["Flags", "Duplicates", "Missing results", "Publications", "Open questions", "Saved reviews"])
    with flagged:
        table = sql(STAMP, "SELECT * FROM quality_flags")
        table["source"] = table["target_id"].str[:5].map(q.NAMES).fillna("Publications")
        unique = mixes["mixture_quality"].value_counts()
        for column, code in zip(st.columns(4), ("Q1", "Q2", "Q3", "Q4")):
            column.metric(f"Mixtures {code}", f"{int(unique.get(code, 0)):,}", help=CODES[code])
        counts = table.groupby(["quality_code", "rule", "source"]).size().unstack(fill_value=0).reset_index().sort_values("quality_code", ascending=False)
        counts["rule"] = counts["rule"].map(pretty)
        st.dataframe(counts, hide_index=True, use_container_width=True)
        rule = st.selectbox("Show the items of", sorted(table["rule"].unique()), format_func=pretty, key="quality_rule")
        st.dataframe(table.loc[table["rule"] == rule, ["target_id", "quality_code", "message", "source", "decided_by"]], hide_index=True, use_container_width=True, height=300)
        st.caption("The limits are working choices in config/validation_rules.yml. Unresolved questions about units and columns are in config/mappings/questions.yml.")
    with repeats:
        pairs = sql(STAMP, """SELECT c.candidate_id, c.relation, c.confidence, c.decision, c.id_a, a.value AS value_a, c.id_b, b.value AS value_b, coalesce(a.unit_id, '') AS unit, c.method, c.target_table
                              FROM duplicate_candidates c LEFT JOIN measurements a ON a.measurement_id = c.id_a LEFT JOIN measurements b ON b.measurement_id = c.id_b ORDER BY 1""")
        a, b, c = st.columns(3)
        a.metric("Pairs to review", f"{(pairs['decision'] == 'open').sum():,}")
        b.metric("Confirmed", f"{(pairs['decision'] == 'confirmed').sum():,}")
        c.metric("Conflicting results", f"{sql(STAMP, 'SELECT count(*) AS n FROM quality_flags WHERE rule = ' + chr(39) + 'same_inputs_different_strength' + chr(39)).iloc[0]['n']:,}",
                 help="Results more than 20% apart for the same reported inputs in one source")
        relation = st.selectbox("Relation", pairs["relation"].unique(), index=list(pairs["relation"].unique()).index("same_test_in_two_databases"),
                                format_func=lambda x: f"{pretty(x)} ({(pairs['relation'] == x).sum():,})", key="pair_relation")
        some = pairs[pairs["relation"] == relation].reset_index(drop=True)
        st.dataframe(some.drop(columns="target_table").dropna(axis=1, how="all"), hide_index=True, use_container_width=True, height=280)
        chosen = st.selectbox("Pair to review", some.index, format_func=lambda i: f"{some.at[i, 'candidate_id']}: {some.at[i, 'id_a']} and {some.at[i, 'id_b']}", key=f"pair_{relation}")
        compare_pair(some.loc[chosen])
        review_form("duplicate_candidates", pair_key(some.at[chosen, "id_a"], some.at[chosen, "id_b"]), DUPLICATES)
    with missing:
        st.dataframe(sql(STAMP, """SELECT missing_code, count(*) AS cells, 'ingredient quantity' AS type FROM mix_components WHERE missing_code IS NOT NULL GROUP BY 1
                                   UNION ALL SELECT missing_code, count(*), 'test result or material property' FROM measurements WHERE missing_code IS NOT NULL GROUP BY 1 ORDER BY 3, 1"""), hide_index=True)
        have = tests[tests["value"].notna()].groupby(["property_id", "source"])["mix_id"].nunique().unstack(fill_value=0)
        have = 100 * have / mixes["source"].value_counts()
        have = have.loc[have.max(axis=1).sort_values(ascending=False).index]
        have.index = [pretty(i) for i in have.index]
        st.markdown("**Mixtures with a result for each property**")
        st.plotly_chart(charts.heatmap(have, 0, 100, charts.BLUES, unit="%", height=32 * len(have) + 80), use_container_width=True)
    with references:
        table = sql(STAMP, """SELECT f.rule, p.doi, p.source_key, p.citation, p.year, f.message FROM quality_flags f JOIN publications p ON p.publication_id = f.target_id
                              WHERE f.target_table = 'publications' ORDER BY 1, 2""")
        st.write(f"{len(table)} flags on publications. The {(mixes['source_id'] == 'DB003').sum()} Stevens mixtures have no publication at all.")
        st.dataframe(table, hide_index=True, use_container_width=True)
    with questions:
        st.write("Questions on units, columns and meaning that the source files do not answer. The proposal is what the import does now.")
        table = yaml.safe_load((ROOT / "config" / "mappings" / "questions.yml").read_text(encoding="utf-8"))
        st.dataframe(pd.DataFrame.from_dict(table, orient="index")[["source", "topic", "question", "proposal", "importance", "decision", "evidence"]], use_container_width=True, height=600)
    with saved:
        decisions = load_reviews(ROOT)
        if decisions:
            st.dataframe(pd.DataFrame(decisions), hide_index=True, use_container_width=True)
        else:
            st.write("No review decision yet." + ("" if ONLINE else " Record one in the Duplicates tab or on the Traceability page."))
        st.caption("File: data/review/decisions.csv. Run scripts/build_database.py to apply new decisions. The last decision on an item is used, and earlier ones stay as history.")


def compare_pair(pair):
    def mix_of(item):
        if pair["target_table"] == "mix_designs":
            return item
        return tests.loc[tests["measurement_id"] == item, "mix_id"].iloc[0]
    left, right = (mixes.set_index("mix_id").loc[mix_of(pair[k])] for k in ("id_a", "id_b"))
    names = ["source", "original_label", "publication", "binder", "fiber_type", "water_cementitious_ratio", "scm_percent", "silica_fume_percent", "superplasticizer_percent", "aggregate_cementitious_ratio", "fiber_volume_total"]
    show = pd.DataFrame({"": [pretty(n) for n in names], pair["id_a"]: [left[n] for n in names], pair["id_b"]: [right[n] for n in names]})
    st.dataframe(show.map(lambda x: "not reported" if x is None or x != x else f"{x:.4g}" if isinstance(x, float) else str(x)), hide_index=True, use_container_width=True)


# ---------- 7. Export ----------
def export_page():
    st.title("Export")
    chosen, used = filters(tests)
    st.caption("Filters: " + ("; ".join(used) or "none"))
    options = chosen["property_id"].value_counts().index
    props = st.multiselect("Properties (none = all)", options, format_func=pretty, key="export_properties")
    if props:
        chosen = chosen[chosen["property_id"].isin(props)]
        used = used + [f"Properties: {', '.join(props)}"]
    empty = int(chosen["value"].isna().sum())
    st.write(f"**{len(chosen):,} results** from {chosen['mix_id'].nunique():,} mixtures" + (f", including {empty} without a usable value" if empty else ""))
    if chosen.empty:
        return
    correction_note(chosen)
    if (chosen["source_id"] == "DB001").any():
        st.warning("The selection contains Rice data (CC BY-NC 4.0). Commercial use is not allowed.")
    kind = st.radio("Format", ["CSV", "Excel", "Parquet", "JSON"], horizontal=True, key="export_kind")
    st.write("The ZIP contains the results, the ingredients, the original cell of every value (provenance.csv), a manifest and the source licences.")
    correction = {**VOLUME["correction"], "enabled": True, "densities_kg_m3": VOLUME["densities"], "air_content_percent": VOLUME["air_content_percent"],
                  "note": "Corrected quantity = reported quantity * volume_factor. Reported values are in the columns *_as_reported"} if CORRECT else None
    request = json.dumps([kind, used, len(chosen), STAMP, correction])
    if st.button("Prepare the file"):
        with st.spinner("Preparing"):
            st.session_state["package"] = (request, q.export_package(DB, chosen, kind, "; ".join(used) or "none", correction, TERMS))
    ready = st.session_state.get("package")
    if ready and ready[0] == request:
        st.download_button("Download", ready[1], file_name=f"drconcrete_{kind.lower()}.zip", mime="application/zip")
    st.dataframe(chosen.head(200), hide_index=True, use_container_width=True, height=300)


{"Overview": overview, "Sources": sources, "Mixtures": mixture_page, "Charts": chart_page, "Traceability": trace_page, "Quality": quality_page, "Export": export_page}[page]()
