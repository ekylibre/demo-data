#!/usr/bin/env python3
"""Contrôle des fichiers générés (W1.8), sans base de données : à lancer après `bin/build.py`.

    uv run bin/validate.py

- manifeste : sommes SHA-256 de chaque fichier listé, aucun fichier généré oublié ;
- ref : identifiants uniques, UUID v5 recalculables depuis le code ;
- Fourmy : identifiants uniques, références résolues, comptes attendus, géométries valides, dates dans la fenêtre ;
- Lyvre : FEC lisibles (18 colonnes), écritures équilibrées, agrégats égaux à expected.json, pièces de N cohérentes ;
- confidentialité : aucun IBAN autre que celui de démo ; aucun des noms interdits (variable DEMO_FORBIDDEN_NAMES,
  une valeur par ligne ou séparées par « ; », fournie par un secret de la CI) dans les fichiers publiés.
Code de sortie 1 au premier ensemble d'erreurs.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402
from shapely import wkt  # noqa: E402

from demodata import CAMPAIGNS, REFERENCE_YEAR  # noqa: E402
from demodata.emit_ref import DEMO_IBAN  # noqa: E402
from demodata.ids import uid  # noqa: E402

GENERATED = ("ref", "lyvre", "fourmy", "aiffel")
IBAN = re.compile(r"\bFR\d{2}[ ]?(?:\d{4}[ ]?){5}\d{3}\b")
errors: list[str] = []


def check(cond: bool, message: str) -> None:
    if not cond:
        errors.append(message)


def manifest() -> dict:
    data = yaml.safe_load((ROOT / "demo-data.yml").read_text(encoding="utf-8"))
    listed = set()
    for part in data["contents"].values():
        for rel, digest in part["sha256"].items():
            path = ROOT / part["path"] / rel
            listed.add(path)
            check(path.exists(), f"manifeste : {path.relative_to(ROOT)} absent")
            if path.exists():
                check(hashlib.sha256(path.read_bytes()).hexdigest() == digest,
                      f"manifeste : somme de {path.relative_to(ROOT)} différente (relancer bin/build.py)")
    for top in GENERATED:
        for path in (ROOT / top).rglob("*"):
            check(not path.is_file() or path in listed, f"manifeste : {path.relative_to(ROOT)} non listé")
    return data


def ref() -> None:
    with open(ROOT / "ref" / "ids.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    codes = Counter(r["code"] for r in rows)
    check(all(n == 1 for n in codes.values()), "ref/ids.csv : codes en double")
    bad = [r["code"] for r in rows if r["uuid"] != uid(r["code"])]
    check(not bad, f"ref/ids.csv : UUID non conformes à uid(code) : {bad[:5]}")


def fourmy(data: dict) -> None:
    for variant in ("", "mini/"):
        fx = json.loads((ROOT / "fourmy" / variant / "gaec-joulin.json").read_text(encoding="utf-8"))
        tables, meta = fx["tables"], fx["meta"]
        name = f"fourmy/{variant}gaec-joulin.json"
        ids = [r["id"] for rows in tables.values() for r in rows if "id" in r]
        dup = [k for k, n in Counter(ids).items() if n > 1]
        check(not dup, f"{name} : identifiants en double {dup[:3]}")
        known = set(ids)
        for p in tables["intervention_parameters"]:
            check(p["ref_id"] in known, f"{name} : paramètre {p['id']} → {p['ref_id']} inconnu")
        for table, rows in tables.items():
            for r in rows:
                for col, value in r.items():
                    if col.endswith("_id") and col not in ("ref_id", "user_id", "device_id") and value:
                        check(value in known, f"{name} : {table}.{col} = {value} inconnu")
        counts = meta["expected"]["counts"]
        for table, rows in tables.items():
            check(counts.get(table) == len(rows), f"{name} : {table} {len(rows)} lignes, attendu {counts.get(table)}")
        for table, col in (("land_parcel_versions", "shape"), ("place_versions", "footprint")):
            for r in tables[table]:
                geom = wkt.loads(r[col].split(";", 1)[1])
                check(geom.is_valid and not geom.is_empty, f"{name} : géométrie invalide {table} {r['id']}")
        low, high = f"{CAMPAIGNS[0] - 1}-01-01", f"{CAMPAIGNS[-1]}-12-31T23:59"
        for i in tables["interventions"]:
            check(low <= i["started_at"] <= high, f"{name} : intervention {i['id']} hors fenêtre ({i['started_at']})")
        with open(ROOT / "fourmy" / variant / meta["positionsFile"], newline="", encoding="utf-8") as f:
            positions = list(csv.DictReader(f))
        check(len(positions) == counts["positions"], f"{name} : {len(positions)} positions, attendu {counts['positions']}")
        bindings = {b["id"] for b in tables["tracker_bindings"]}
        seen = set()
        for p in positions:
            key = (p["binding_id"], p["time"])
            check(p["binding_id"] in bindings and key not in seen, f"{name} : position {key} orpheline ou en double")
            seen.add(key)
    expected = data["expected"]
    fx = json.loads((ROOT / "fourmy" / "gaec-joulin.json").read_text(encoding="utf-8"))
    check(len(fx["tables"]["land_parcels"]) == expected["parcels"], "manifeste : nombre de parcelles")
    check(len(fx["tables"]["interventions"]) == expected["interventions"], "manifeste : nombre d'interventions")


def lyvre() -> None:
    base = ROOT / "lyvre"
    expected = json.loads((base / "expected.json").read_text(encoding="utf-8"))
    profile = json.loads((base / "profile.json").read_text(encoding="utf-8"))
    for fy in profile["fiscal_years"]:
        name = fy["file"]
        lines = (base / name).read_text(encoding="utf-8").splitlines()
        header, rows = lines[0].split("\t"), [l.split("\t") for l in lines[1:]]
        check(len(header) == 18 and all(len(r) == 18 for r in rows), f"lyvre/{name} : 18 colonnes attendues")
        entries, by_class = defaultdict(Decimal), defaultdict(Decimal)
        debit = credit = Decimal(0)
        for r in rows:
            d, c = Decimal(r[11].replace(",", ".")), Decimal(r[12].replace(",", "."))
            entries[(r[0], r[2])] += d - c
            by_class[r[4][0]] += d - c
            debit, credit = debit + d, credit + c
            check(fy["start"].replace("-", "") <= r[3] <= fy["end"].replace("-", ""), f"lyvre/{name} : date {r[3]} hors exercice")
        unbalanced = [k for k, v in entries.items() if v]
        check(not unbalanced, f"lyvre/{name} : écritures déséquilibrées {unbalanced[:3]}")
        exp = expected[name]
        check(exp["lines"] == len(rows) and exp["total_debit_cents"] == int(debit * 100)
              and exp["total_credit_cents"] == int(credit * 100), f"lyvre/{name} : totaux ≠ expected.json")
        check(exp["result_cents"] == -int((by_class["6"] + by_class["7"]) * 100), f"lyvre/{name} : résultat ≠ expected.json")
    n = {k: json.loads((base / "n" / f"{k}.json").read_text(encoding="utf-8")) for k in expected["n"]}
    for k, rows in n.items():
        check(len(rows) == expected["n"][k], f"lyvre/n/{k}.json : {len(rows)} lignes, attendu {expected['n'][k]}")
    names = {e["name"] for e in n["entities"]}
    for kind in ("sales", "purchases"):
        for p in n[kind]:
            check(p["date"].startswith(str(REFERENCE_YEAR)), f"lyvre/n/{kind} {p['ref']} : date hors année de référence")
            check(p["entity"] in names, f"lyvre/n/{kind} {p['ref']} : tiers {p['entity']} absent de entities.json")
            check(Decimal(p["untaxed"]) + Decimal(p["tax"]) == Decimal(p["total"]), f"lyvre/n/{kind} {p['ref']} : HT + TVA ≠ TTC")
    for e in n["entries"]:
        check(sum(Decimal(l["debit"]) - Decimal(l["credit"]) for l in e["lines"]) == 0, f"lyvre/n/entries {e['id']} déséquilibrée")
    for a in n["assets"]:
        check(Decimal(a["prior_depreciation"]) <= Decimal(a["amount"]), f"lyvre/n/assets {a['code']} : amortissements > valeur")
    # Livraisons : chaque bon cite une vente qui le cite, chez le même client ; les bons d'une vente portent sa
    # quantité ; chaque article livré est au catalogue.
    sales = {s["id"]: s for s in n["sales"]}
    articles = {p["article"] for p in n["products"]}
    for note in n["deliveries"]:
        sale = sales.get(note["sale"])
        check(sale is not None and note["id"] in sale.get("deliveries", []) and sale["entity"] == note["entity"],
              f"lyvre/n/deliveries {note['id']} : vente absente ou d'un autre client")
        check(note["date"].startswith(str(REFERENCE_YEAR)), f"lyvre/n/deliveries {note['id']} : date hors année de référence")
        check(all(l["article"] in articles for l in note["lines"]), f"lyvre/n/deliveries {note['id']} : article hors catalogue")
    for sale in sales.values():
        if sale.get("deliveries"):
            notes = [d for d in n["deliveries"] if d["sale"] == sale["id"]]
            check(sorted(d["id"] for d in notes) == sorted(sale["deliveries"]), f"lyvre/n/sales {sale['ref']} : bons ≠ deliveries.json")
            delivered = sum(Decimal(str(l["quantity"])) for d in notes for l in d["lines"])
            check(delivered == Decimal(str(sale["lines"][0]["quantity"])), f"lyvre/n/sales {sale['ref']} : quantité livrée ≠ facturée")
    # Aucun texte visible avec une année : les chargeurs décalent les dates, pas les libellés ni les numéros.
    year = re.compile(r"(?<!\d)20\d{2}(?!\d)")
    visible = ("label", "name", "program", "invoice_number", "description", "notes")

    def walk(node, where):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in visible and isinstance(value, str):
                    check(not year.search(value), f"{where} : année dans « {value} » (non décalée au chargement)")
                walk(value, where)
        elif isinstance(node, list):
            for value in node:
                walk(value, where)
    for name, data in n.items():
        walk(data, f"lyvre/n/{name}.json")


def confidentiality() -> None:
    forbidden = [x.strip().lower() for x in re.split(r"[;\n]", os.environ.get("DEMO_FORBIDDEN_NAMES", "")) if x.strip()]
    if not forbidden:
        print("confidentialité : DEMO_FORBIDDEN_NAMES vide, contrôle des noms sauté")
    for top in GENERATED + ("sources",):
        for path in (ROOT / top).rglob("*"):
            if not path.is_file() or path.suffix not in (".json", ".yml", ".txt", ".csv", ".md"):
                continue
            text = path.read_text(encoding="utf-8")
            for m in IBAN.finditer(text):
                check(m.group(0).replace(" ", "") == DEMO_IBAN, f"{path.relative_to(ROOT)} : IBAN non neutralisé")
            low = text.lower()
            for name in forbidden:
                # le nom n'est jamais écrit dans le journal de la CI
                check(name not in low, f"{path.relative_to(ROOT)} : nom interdit n°{forbidden.index(name) + 1}")


def main() -> int:
    data = manifest()
    ref()
    fourmy(data)
    lyvre()
    confidentiality()
    if errors:
        print(f"{len(errors)} erreur(s) :")
        for e in errors[:50]:
            print(" -", e)
        return 1
    print(f"Validation : OK ({data['version']}, {data['expected']['parcels']} parcelles, "
          f"{data['expected']['interventions']} interventions, {data['expected']['positions']} positions)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
