"""Manual review decisions. They are kept in data/review/decisions.csv and read again at each build.

The original files and the imported values are never changed.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

COLUMNS = ["decided_at", "reviewer", "target_table", "target_id", "decision", "note"]
QUALITY = {"verified against the publication": "Q5", "accepted after review": "Q1", "needs review": "Q2", "serious inconsistency": "Q3", "unusable": "Q4"}
DUPLICATES = {"confirmed duplicate": "confirmed", "not a duplicate": "rejected", "undecided": "open"}


def path_of(root: Path) -> Path:
    return root / "data" / "review" / "decisions.csv"


def load_reviews(root: Path) -> list[dict]:
    path = path_of(root)
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def save_review(root: Path, reviewer: str, target_table: str, target_id: str, decision: str, note: str) -> None:
    """Add one line. Earlier decisions stay in the file as history."""
    allowed = DUPLICATES if target_table == "duplicate_candidates" else QUALITY
    if decision not in allowed or not reviewer.strip():
        raise ValueError("Give a reviewer name and a known decision")
    if decision.startswith("verified") and not note.strip():
        raise ValueError("Give the page, table or figure of the publication in the note")
    path = path_of(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with open(path, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, COLUMNS)
        if new:
            writer.writeheader()
        writer.writerow({"decided_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "reviewer": reviewer.strip(),
                         "target_table": target_table, "target_id": target_id, "decision": decision, "note": note.strip()})


def latest(reviews: list[dict]) -> dict[tuple[str, str], dict]:
    return {(r["target_table"], r["target_id"]): r for r in reviews}


def pair_key(a: str, z: str) -> str:
    return f"{a} = {z}"


def apply_reviews(b, root: Path) -> list[str]:
    """Apply the latest decision on each item. Returns decisions whose item no longer exists."""
    decisions = latest(load_reviews(root))
    measurements = {m["measurement_id"]: m for m in b.rows["measurements"]}
    mixes = {m["mix_id"]: m for m in b.rows["mix_designs"]}
    pairs = {pair_key(d["id_a"], d["id_b"]): d for d in b.rows["duplicate_candidates"]}
    lost, confirmed = [], []
    for (table, target), r in decisions.items():
        if table == "duplicate_candidates" and target in pairs:
            pairs[target].update(decision=DUPLICATES[r["decision"]], decided_by=r["reviewer"])
            if r["decision"] == "confirmed duplicate":
                confirmed.append(pairs[target])
        elif table == "measurements" and target in measurements:
            code = QUALITY[r["decision"]]
            measurements[target]["quality_code"] = code
            b.add("quality_flags", flag_id=f"R{len(b.rows['quality_flags']) + 1:06d}", target_table=table, target_id=target, rule="manual_review",
                  quality_code=code, message=f"{r['decision']}. {r['note']}".strip(), decided_by=r["reviewer"], decided_at=r["decided_at"])
        else:
            lost.append(f"{table} {target}")
    from drconcrete.analytics.weights import linked_groups
    for table, items in (("measurements", measurements), ("mix_designs", mixes)):
        links = [(d["id_a"], d["id_b"]) for d in confirmed if d["target_table"] == table]
        names = sorted({x for pair in links for x in pair})
        for item, canonical in linked_groups(names, links).items():
            items[item]["canonical_id"] = canonical
    return lost
