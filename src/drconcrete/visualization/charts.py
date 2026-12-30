"""Plotly charts with one fixed color and marker for each source."""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

SOURCE_COLOR = {"Rice": "#2a78d6", "UNSW": "#eb6834", "Stevens (Mahjoubi & Bao)": "#1baf7a", "BOxCrete": "#4a3aa7"}
SOURCE_MARKER = {"Rice": "circle", "UNSW": "diamond", "Stevens (Mahjoubi & Bao)": "square", "BOxCrete": "triangle-up"}
SEQUENCE = ["#2a78d6", "#eb6834", "#1baf7a"]            # three groups at most, the rest is gray
OTHER = "#a3a3a3"
# Main SCM of the mixture. Filled marker = the only SCM, open marker = blended with other SCMs.
SCM_STYLE = {"fly ash": ("#2a78d6", "circle"), "slag": ("#1baf7a", "square"), "silica fume": ("#eb6834", "diamond"), "calcined clay or metakaolin": ("#4a3aa7", "triangle-up")}
# Superplasticizer type. Gray = no information on the chemistry.
SP_STYLE = {"none (reported as 0)": ("#a3a3a3", "circle-open"), "type not reported (dosage only)": ("#c4c4c4", "circle"), "described, chemistry not stated": ("#6b6b6b", "x-thin-open"),
            "polycarboxylate": ("#2a78d6", "circle"), "naphthalene": ("#eb6834", "diamond"), "acrylic": ("#1baf7a", "square"), "viscosity agent": ("#4a3aa7", "triangle-up")}
BLUES = [[0, "#eef5fe"], [0.25, "#b6d5f8"], [0.5, "#6aabf1"], [0.75, "#2370cd"], [1, "#0e3d7e"]]
DIVERGING = [[0, "#b8431a"], [0.25, "#f3b497"], [0.5, "#f1f1f1"], [0.75, "#9dc8f7"], [1, "#1757ac"]]


def layout(figure: go.Figure, x: str = "", y: str = "", height: int = 460) -> go.Figure:
    figure.update_layout(template="plotly_white", height=height, margin=dict(l=10, r=10, t=30, b=10), font=dict(color="#333333", size=13),
                         legend=dict(orientation="h", y=1.08, x=0, title=None), hoverlabel=dict(bgcolor="white"))
    figure.update_xaxes(title=x, gridcolor="#eeeeee", zeroline=False, automargin=True)
    figure.update_yaxes(title=y, gridcolor="#eeeeee", zeroline=False, automargin=True)
    return figure


def scatter(table: pd.DataFrame, x: str, y: str, x_title: str, y_title: str, group: str = "source", log_x: bool = False) -> go.Figure:
    """Points colored by source, or by the three largest groups of another column."""
    figure = go.Figure()
    values = table[group].fillna("not reported").astype(str)
    if group == "source":
        order, color, symbols = [s for s in SOURCE_COLOR if (values == s).any()], SOURCE_COLOR, SOURCE_MARKER
    elif group == "sp_type":
        values = values.where(values.isin(SP_STYLE), "all others")
        order = [s for s in ["all others", *SP_STYLE] if (values == s).any()]
        color, symbols = ({k: v[i] for k, v in SP_STYLE.items()} for i in (0, 1))
    else:
        order = values.value_counts().index[:3].tolist()
        color, symbols = dict(zip(order, SEQUENCE)), {}
        values = values.where(values.isin(order), "all others")
        order = (["all others"] if (values == "all others").any() else []) + order
    for name in order:
        t = table[values == name]
        figure.add_trace(go.Scattergl(
            x=t[x], y=t[y], mode="markers", name=f"{name[:45]} ({len(t):,})",
            marker=dict(size=8, opacity=0.55, color=color.get(name, OTHER), symbol=symbols.get(name, "circle"),
                        line=dict(width=1.4, color=color.get(name, OTHER)) if symbols.get(name, "").endswith("-open") else dict(width=0.5, color="white")),
            customdata=t[["measurement_id", "source", "publication", "age_days", "quality_code"]].fillna("not reported").to_numpy(),
            hovertemplate=f"{x_title}: %{{x:.4g}}<br>{y_title}: %{{y:.4g}}<br>%{{customdata[1]}}, %{{customdata[2]}}<br>Age: %{{customdata[3]}} days, quality %{{customdata[4]}}"
                          "<br>%{customdata[0]}<extra></extra>"))
    layout(figure, x_title, y_title, 520)
    if log_x:
        figure.update_xaxes(type="log")
    return figure


def scm_scatter(table: pd.DataFrame, x: str, y: str, x_title: str, y_title: str, log_x: bool = False, panels: bool = False) -> go.Figure:
    """Color and marker show the SCM with the largest quantity. With panels, each main SCM has its own plot."""
    from plotly.subplots import make_subplots
    blend = table["scm_type"].str.endswith(" + others")
    main = table["scm_type"].str.replace(" + others", "", regex=False)
    main = main.where(main.isin(SCM_STYLE) | (main == "no SCM"), "other SCM")
    names = [n for n in ["no SCM", "other SCM", *SCM_STYLE] if (main == n).any()]
    order = [n for n in [*SCM_STYLE, "other SCM", "no SCM"] if n in names]
    rows = (len(order) + 1) // 2
    figure = make_subplots(rows=rows, cols=2, shared_xaxes="all", shared_yaxes="all", subplot_titles=[n[0].upper() + n[1:] for n in order], horizontal_spacing=0.04,
                           vertical_spacing=0.09) if panels else go.Figure()
    for name in names:
        color, symbol = SCM_STYLE.get(name, ("#6b6b6b", "x-thin") if name == "other SCM" else ("#c4c4c4", "circle"))
        for mixed in (False, True):
            t = table[(main == name) & (blend == mixed)]
            if t.empty:
                continue
            open_marker = mixed or name == "other SCM"
            place = dict(row=order.index(name) // 2 + 1, col=order.index(name) % 2 + 1) if panels else {}
            figure.add_trace(go.Scattergl(
                x=t[x], y=t[y], mode="markers", name=f"{name}{' + others' if mixed else ''} ({len(t):,})", legendrank=1000 + 2 * order.index(name) + mixed,
                marker=dict(size=8, opacity=0.65, color=color, symbol=symbol + ("-open" if open_marker else ""), line=dict(width=1.4 if open_marker else 0.5, color=color if open_marker else "white")),
                customdata=t[["measurement_id", "source", "publication", "age_days", "binder"]].fillna("not reported").to_numpy(),
                hovertemplate=f"{x_title}: %{{x:.4g}}<br>{y_title}: %{{y:.4g}}<br>%{{customdata[4]}}<br>%{{customdata[1]}}, %{{customdata[2]}}<br>Age: %{{customdata[3]}} days"
                              "<br>%{customdata[0]}<extra></extra>"), **place)
    layout(figure, "", "", 300 * rows + 160 if panels else 660)
    if panels:
        figure.update_xaxes(title=x_title, row=rows)
        figure.update_yaxes(title=y_title, col=1)
        figure.update_xaxes(showticklabels=True)
    else:
        figure.update_xaxes(title=x_title)
        figure.update_yaxes(title=y_title)
    figure.update_layout(legend=dict(y=-0.08 if panels else -0.16, yanchor="top"))
    if log_x:
        figure.update_xaxes(type="log")
    return figure


def bars(values: pd.Series, x_title: str, height: int | None = None) -> go.Figure:
    """Horizontal bars, largest on top."""
    v = values.sort_values()
    figure = go.Figure(go.Bar(x=v.to_numpy(), y=[str(i)[:60] for i in v.index], orientation="h", marker=dict(color="#2a78d6"), text=[f"{x:,.4g}" if x < 1000 else f"{x:,.0f}" for x in v],
                              textposition="outside", cliponaxis=False, hovertemplate="%{y}: %{x:,}<extra></extra>"))
    layout(figure, x_title, "", height or max(220, 34 * len(v) + 80))
    figure.update_layout(bargap=0.3, margin=dict(r=60))
    figure.update_yaxes(type="category")
    return figure


def histograms(table: pd.DataFrame, column: str, title: str) -> go.Figure:
    """One small panel per source with the same horizontal axis."""
    from plotly.subplots import make_subplots
    names = [s for s in SOURCE_COLOR if table.loc[table["source"] == s, column].notna().any()]
    if not names:
        return layout(go.Figure())
    figure = make_subplots(rows=len(names), cols=1, shared_xaxes=True, vertical_spacing=0.07, subplot_titles=names)
    low, high = table[column].min(), table[column].max()
    for i, name in enumerate(names, 1):
        figure.add_trace(go.Histogram(x=table.loc[table["source"] == name, column], xbins=dict(start=low, end=high + 1e-9, size=(high - low) / 40 or 1), marker=dict(color=SOURCE_COLOR[name], line=dict(width=1, color="white")),
                                      showlegend=False, hovertemplate="%{x}: %{y:,}<extra>" + name + "</extra>"), row=i, col=1)
    layout(figure, "", "count", 150 * len(names) + 90)
    figure.update_xaxes(title=title, row=len(names), col=1)
    return figure


def heatmap(matrix: pd.DataFrame, low: float, high: float, colors: list, unit: str = "", height: int = 480, digits: int = 0) -> go.Figure:
    text = matrix.map(lambda v: "" if pd.isna(v) else f"{v:.{digits}f}{unit}")
    middle = [[("" if pd.isna(v) else ("white" if (abs(v) if low < 0 else v) > 0.6 * high else "#333333")) for v in row] for row in matrix.to_numpy()]
    figure = go.Figure(go.Heatmap(z=matrix.to_numpy(float), x=list(matrix.columns), y=list(matrix.index), zmin=low, zmax=high, colorscale=colors, xgap=2, ygap=2,
                                  colorbar=dict(title=unit, thickness=12), hovertemplate="%{y}, %{x}: %{z:.2f}" + unit + "<extra></extra>"))
    for i, row in enumerate(matrix.index):
        for j, column in enumerate(matrix.columns):
            if text.iloc[i, j]:
                figure.add_annotation(x=column, y=row, text=text.iloc[i, j], showarrow=False, font=dict(size=12, color=middle[i][j]))
    layout(figure, "", "", height)
    figure.update_yaxes(autorange="reversed", showgrid=False)
    figure.update_xaxes(showgrid=False)
    return figure
