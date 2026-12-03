#!/usr/bin/env python3
"""Agrège les itinéraires techniques d'une sauvegarde de tenant Ekylibre.

Usage : uv run bin/analyse_itineraires.py <sauvegarde.zip> [--min 2]

Lit le dump SQL contenu dans l'archive (sans l'extraire sur disque) et imprime
seulement des agrégats : par culture et par procédure, le nombre
d'interventions, les mois où elles ont lieu et les intrants avec leur dose
médiane. Aucune ligne de la sauvegarde n'est recopiée : les modèles
d'itinéraires de `sources/itineraires/` sont écrits à la main à partir de ces
agrégats (exigence J13).
"""
from __future__ import annotations

import argparse
import collections
import io
import statistics
import sys
import zipfile

TABLES = {
    "interventions": ("id", "procedure_name", "started_at"),
    "intervention_parameters": ("intervention_id", "type", "product_id", "variant_id", "quantity_value",
                                "quantity_handler", "reference_name"),
    "products": ("id", "activity_production_id", "variety", "type"),
    "activity_productions": ("id", "activity_id"),
    "activities": ("id", "name", "cultivation_variety"),
    "product_nature_variants": ("id", "name", "reference_name"),
}


def _unescape(value: str) -> str | None:
    if value == r"\N":
        return None
    return value.replace(r"\t", "\t").replace(r"\n", "\n").replace("\\\\", "\\")


def read_copies(stream) -> dict[str, list[dict]]:
    """Lit les blocs COPY des tables voulues (toutes les tables du même nom, quel que soit le schéma)."""
    out: dict[str, list[dict]] = {t: [] for t in TABLES}
    current, columns = None, None
    for raw in stream:
        line = raw.decode("utf-8", "replace").rstrip("\n")
        if current is None:
            if line.startswith("COPY "):
                head = line[5:]
                name = head.split(" ", 1)[0].split(".")[-1].strip('"')
                if name in TABLES:
                    current = name
                    columns = [c.strip().strip('"') for c in head[head.index("(") + 1:head.index(")")].split(",")]
            continue
        if line == r"\.":
            current = None
            continue
        values = [_unescape(v) for v in line.split("\t")]
        row = dict(zip(columns, values))
        out[current].append({k: row.get(k) for k in TABLES[current]})
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("archive")
    parser.add_argument("--min", type=int, default=2, help="seuil d'occurrences pour imprimer une ligne")
    args = parser.parse_args()

    with zipfile.ZipFile(args.archive) as z:
        name = next(n for n in z.namelist() if n.endswith(".sql") and "/" not in n)
        with z.open(name) as f:
            data = read_copies(io.BufferedReader(f))

    activities = {r["id"]: r for r in data["activities"]}
    productions = {r["id"]: activities.get(r["activity_id"]) for r in data["activity_productions"]}
    products = {r["id"]: r for r in data["products"]}
    variants = {r["id"]: r for r in data["product_nature_variants"]}
    interventions = {r["id"]: r for r in data["interventions"]}

    crop_of: dict[str, str] = {}
    inputs: dict[str, list[tuple[str, float | None, str | None]]] = collections.defaultdict(list)
    for p in data["intervention_parameters"]:
        iid = p["intervention_id"]
        if p["type"] == "InterventionTarget" and iid not in crop_of:
            prod = products.get(p["product_id"]) or {}
            act = productions.get(prod.get("activity_production_id"))
            crop = (act or {}).get("cultivation_variety") or prod.get("variety")
            if crop:
                crop_of[iid] = crop
        elif p["type"] == "InterventionInput":
            v = variants.get(p["variant_id"]) or {}
            ref = v.get("reference_name") or v.get("name") or "?"
            qty = float(p["quantity_value"]) if p["quantity_value"] not in (None, "") else None
            inputs[iid].append((ref, qty, p["quantity_handler"]))

    groups: dict[tuple[str, str], dict] = {}
    for iid, i in interventions.items():
        crop = crop_of.get(iid, "-")
        g = groups.setdefault((crop, i["procedure_name"]), {"n": 0, "months": collections.Counter(),
                                                             "inputs": collections.defaultdict(list)})
        g["n"] += 1
        if i["started_at"]:
            g["months"][int(i["started_at"][5:7])] += 1
        for ref, qty, handler in inputs.get(iid, []):
            g["inputs"][(ref, handler)].append(qty)

    w = sys.stdout.write
    w("culture\tprocédure\tnb\tmois\tintrants (référence, unité, dose médiane, nb)\n")
    for (crop, proc), g in sorted(groups.items(), key=lambda kv: (kv[0][0], -kv[1]["n"])):
        if g["n"] < args.min:
            continue
        months = ",".join(f"{m}:{c}" for m, c in sorted(g["months"].items()))
        ins = "; ".join(
            f"{ref} {handler or ''} {statistics.median([q for q in qs if q is not None]):g} ({len(qs)})"
            if any(q is not None for q in qs) else f"{ref} ({len(qs)})"
            for (ref, handler), qs in sorted(g["inputs"].items(), key=lambda kv: -len(kv[1]))[:6]
        )
        w(f"{crop}\t{proc}\t{g['n']}\t{months}\t{ins}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
