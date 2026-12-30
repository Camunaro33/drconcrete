"""Weights and groups for fair statistics and, later, for model training. No model is trained here."""
from __future__ import annotations

import numpy as np
import pandas as pd


def balanced_weights(groups: pd.Series) -> pd.Series:
    """Every group gets the same total weight. The mean weight is 1.

    With groups = boxes of the variables, this is the idea of Bazant and Li (2008): the weight of a
    point is inversely proportional to the number of points in its box.
    """
    groups = groups.astype("object").where(groups.notna(), "(unknown)")
    size = groups.map(groups.value_counts())
    weight = 1 / size.astype(float)
    return weight * len(groups) / weight.sum()


def boxes(table: pd.DataFrame, edges: dict[str, list[float]]) -> pd.Series:
    """Name of the box of each row. Rows with a missing variable have no box."""
    parts = [pd.cut(table[c], e, include_lowest=True).astype("string") for c, e in edges.items()]
    out = parts[0]
    for p in parts[1:]:
        out = out + " | " + p
    return out


def effective_number(groups: pd.Series) -> float:
    """Number of equal-sized groups that would give the same concentration (inverse Simpson index)."""
    share = groups.value_counts(normalize=True)
    return float(1 / (share ** 2).sum())


def linked_groups(items: list, links: list[tuple]) -> pd.Series:
    """Join items that are linked, directly or not. Use one group per fold in cross-validation."""
    parent = {i: i for i in items}

    def top(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for a, z in links:
        a, z = top(a), top(z)
        if a != z:
            parent[max(a, z)] = min(a, z)
    return pd.Series({i: top(i) for i in items})


def weighted_mean(values: pd.Series, weight: pd.Series) -> float:
    ok = values.notna() & weight.notna()
    return float(np.average(values[ok].astype(float), weights=weight[ok]))
