#!/usr/bin/env python3
"""Contrôle des fichiers générés (W1.8), sans base de données : à lancer après `bin/build.py`.

    uv run bin/validate.py

- manifeste : sommes SHA-256 de chaque fichier listé, aucun fichier généré oublié ;
- ref : identifiants uniques, UUID v5 recalculables depuis le code ;
- Fourmy : identifiants uniques, références résolues, comptes attendus, géométries valides, dates dans la fenêtre ;
  compléments (retours de test) : une fiche sol du référentiel par parcelle, production de référence connue pour
  chaque activité, photos JPEG < 2 Mio sans EXIF et licence présente, avatars conformes, siège placé,
  TVA conforme au SIREN et identique dans ref/, Lyvre et Fourmy ;
- calendrier (J-1) : au 1er de chaque mois, après décalage des dates, au moins une intervention faite dans les
  60 derniers jours et une prévue dans les 30 jours à venir ;
- Lyvre : FEC lisibles (18 colonnes), écritures équilibrées, agrégats égaux à expected.json, libellés sans année ;
  pièces de N-1 (n1/) et N (n/) cohérentes, dans leur exercice, sans identifiant partagé ;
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

from datetime import date, datetime, timedelta  # noqa: E402

from demodata import CAMPAIGNS, REFERENCE_YEAR  # noqa: E402
from demodata.dates import delta_for, shift_datetime  # noqa: E402
from demodata.emit_ref import DEMO_IBAN, fr_vat_number  # noqa: E402
from demodata.ids import uid  # noqa: E402

GENERATED = ("ref", "lyvre", "fourmy", "aiffel")
IBAN = re.compile(r"\bFR\d{2}[ ]?(?:\d{4}[ ]?){5}\d{3}\b")
errors: list[str] = []

# Référentiel des types de sol de Fourmy (@fourmy/fertilization-refs, NA_SOIL_TYPES, annexe 7 Nouvelle-Aquitaine).
NA_SOIL_TYPES = {"argilo_calcaire", "sableux", "fond_vallee_terres_noires", "marais_argileux_sodiques", "limoneux",
                 "terrasses_vallees", "sur_granite", "argileux_sablo_argileux"}
# Productions de référence Lexicon admises pour les activités : présentes dans lexicon_production_ift de Fourmy
# (relevé sur la démo le 04/12/2026). En ajouter une ici après l'avoir vérifiée dans ce référentiel.
LEXICON_PRODUCTIONS = {"silage_corn", "winter_common_wheat", "meadow", "winter_triticale", "sunflower", "soy", "alfalfa"}
# Contrat avatarWrite de Fourmy (packages/contracts/src/equipments.ts).
AVATAR_TEMPLATES = {"tractor", "self_propelled", "sower", "rotary_harrow", "plough", "mounted_sprayer",
                    "fertilizer_spreader", "disc_harrow", "roller", "mounted_tool", "trailed_tool", "trailed_sprayer",
                    "trailer", "box"}
AVATAR_METERS = {"lengthM", "widthM", "heightM", "wheelbaseM", "frontWheelDiameterM", "rearWheelDiameterM",
                 "workingWidthM", "hitchOffsetM"}
HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
MAX_PHOTO_BYTES = 2 * 1024 * 1024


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
        fourmy_complements(name, fx)
    expected = data["expected"]
    fx = json.loads((ROOT / "fourmy" / "gaec-joulin.json").read_text(encoding="utf-8"))
    check(len(fx["tables"]["land_parcels"]) == expected["parcels"], "manifeste : nombre de parcelles")
    check(len(fx["tables"]["interventions"]) == expected["interventions"], "manifeste : nombre d'interventions")


def calendar(years=(REFERENCE_YEAR, REFERENCE_YEAR + 1)) -> None:
    """Critère d'acceptation des démos : à toute date, du fait récent et du prévu proche (Fourmy)."""
    fx = json.loads((ROOT / "fourmy" / "gaec-joulin.json").read_text(encoding="utf-8"))
    starts = [datetime.fromisoformat(i["started_at"]) for i in fx["tables"]["interventions"]]
    for year in years:
        for month in range(1, 13):
            today = date(year, month, 1)
            shifted = sorted(shift_datetime(s, delta_for(today)).date() for s in starts)
            done = any(today - timedelta(days=60) <= d <= today for d in shifted)
            planned = any(today < d <= today + timedelta(days=30) for d in shifted)
            check(done, f"calendrier : aucune intervention faite dans les 60 jours avant le {today}")
            check(planned, f"calendrier : aucune intervention prévue dans les 30 jours après le {today}")


def fourmy_complements(name: str, fx: dict) -> None:
    """Compléments des retours de test de demo.fourmy.org (04/12/2026)."""
    tables, upserts, meta = fx["tables"], fx.get("upserts", {}), fx["meta"]
    for table, info in meta.get("upserts", {}).items():
        check(len(upserts.get(table, [])) == info["count"], f"{name} : upserts.{table} ≠ meta.upserts")
    parcels = {p["id"] for p in tables["land_parcels"]}
    soils = upserts.get("parcel_soils", [])
    check({s["land_parcel_id"] for s in soils} == parcels and len(soils) == len(parcels),
          f"{name} : une fiche sol par parcelle attendue ({len(soils)} pour {len(parcels)})")
    for s in soils:
        check(s["soil_type"] in NA_SOIL_TYPES and s["soil_type_region"] == "nouvelle-aquitaine",
              f"{name} : type de sol {s['soil_type']!r} hors référentiel Nouvelle-Aquitaine")
    for a in tables["activities"]:
        check(a["reference"] in LEXICON_PRODUCTIONS, f"{name} : activité {a['name']} : référence {a['reference']!r} inconnue")
    hq = upserts.get("farm_sites", [])
    check(len(hq) == 1 and hq[0]["is_headquarters"], f"{name} : un siège attendu")
    for site in hq:
        point = wkt.loads(site["location"].split(";", 1)[1])
        check(-5.5 < point.x < 10 and 41 < point.y < 51.5, f"{name} : siège hors de France ({point.x}, {point.y})")
    photos = {p["id"]: p for p in tables.get("person_photos", [])}
    for p in photos.values():
        data = bytes.fromhex(p["bytes"][2:]) if p["bytes"].startswith("\\x") else b""
        check(data[:3] == b"\xff\xd8\xff" and p["media_type"] == "image/jpeg", f"{name} : photo {p['id']} : JPEG attendu")
        check(len(data) == p["size"] <= MAX_PHOTO_BYTES, f"{name} : photo {p['id']} : taille ({p['size']})")
        check(hashlib.sha256(data).hexdigest() == p["sha256"], f"{name} : photo {p['id']} : sha256")
        check(b"Exif\x00\x00" not in data, f"{name} : photo {p['id']} : métadonnées EXIF présentes")
    check(not photos or (ROOT / "sources" / "photos" / "LICENSE.md").exists(), "sources/photos/LICENSE.md absent")
    for e in tables["equipments"]:
        av = e.get("avatar")
        if not av:
            continue
        check(av.get("template") in AVATAR_TEMPLATES, f"{name} : avatar de {e['name']} : gabarit inconnu")
        check(all(0 < av[k] <= 60 for k in AVATAR_METERS if av.get(k) is not None)
              and set(av) <= AVATAR_METERS | {"template", "colors", "logo"},
              f"{name} : avatar de {e['name']} : champs ou dimensions hors contrat avatarWrite")
        check(all(HEX_COLOR.match(c) for c in (av.get("colors") or {}).values()),
              f"{name} : avatar de {e['name']} : couleur invalide")
    farm = tables["farms"][0]
    ref = yaml.safe_load((ROOT / "ref" / "farm.yml").read_text(encoding="utf-8"))
    lyvre_vat = json.loads((ROOT / "lyvre" / "profile.json").read_text(encoding="utf-8"))["organization"]["vat_number"]
    check(farm["vat_number"] == fr_vat_number(farm["siret"][:9]) == ref["vat_number"] == lyvre_vat,
          f"{name} : TVA {farm['vat_number']} ≠ clé du SIREN, ref/farm.yml ou Lyvre ({lyvre_vat})")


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
    shared = {k: json.loads((base / "n" / f"{k}.json").read_text(encoding="utf-8")) for k in ("entities", "products")}
    names = {e["name"] for e in shared["entities"]}
    articles = {p["article"] for p in shared["products"]}
    all_ids: list[str] = []
    # Exercices saisis (format 2) : N-1 dans n1/, N dans n/ ; tiers et catalogue dans n/, pour les deux.
    for folder, fy_year in (("n1", REFERENCE_YEAR - 1), ("n", REFERENCE_YEAR)):
        n = {k: json.loads((base / folder / f"{k}.json").read_text(encoding="utf-8")) for k in expected[folder]}
        lyvre_pieces(folder, fy_year, n, expected[folder], names, articles)
        all_ids += [row["id"] for rows in n.values() for row in rows]
    dup = [k for k, v in Counter(all_ids).items() if v > 1]
    check(not dup, f"lyvre : identifiants en double entre n1/ et n/ {dup[:3]}")
    profile = json.loads((base / "profile.json").read_text(encoding="utf-8"))
    check([y["dir"] for y in profile.get("entered_years", [])] + [profile["current_year"].get("dir")] == ["n1", "n"],
          "lyvre/profile.json : exercices saisis attendus n1 puis n")
    # J-2 : pas d'année dans les libellés des FEC non plus (seules les dates sont décalées au chargement).
    year = re.compile(r"(?<!\d)20\d{2}(?!\d)")
    for fy in profile["fiscal_years"]:
        with open(base / fy["file"], encoding="utf-8") as f:
            for r in list(csv.reader(f, delimiter="\t"))[1:]:
                check(not year.search(r[10]), f"lyvre/{fy['file']} : année dans le libellé « {r[10]} »")


def lyvre_pieces(folder: str, fy_year: int, n: dict, expected_counts: dict, names: set, articles: set) -> None:
    where = f"lyvre/{folder}"
    for k, rows in n.items():
        check(len(rows) == expected_counts[k], f"{where}/{k}.json : {len(rows)} lignes, attendu {expected_counts[k]}")
    for kind in ("sales", "purchases"):
        for p in n[kind]:
            check(p["date"].startswith(str(fy_year)), f"{where}/{kind} {p['ref']} : date hors exercice {fy_year}")
            check(p["entity"] in names, f"{where}/{kind} {p['ref']} : tiers {p['entity']} absent de n/entities.json")
            check(Decimal(p["untaxed"]) + Decimal(p["tax"]) == Decimal(p["total"]), f"{where}/{kind} {p['ref']} : HT + TVA ≠ TTC")
    for e in n["entries"]:
        check(e["date"].startswith(str(fy_year)), f"{where}/entries {e['id']} : date hors exercice {fy_year}")
        check(sum(Decimal(l["debit"]) - Decimal(l["credit"]) for l in e["lines"]) == 0, f"{where}/entries {e['id']} déséquilibrée")
    for a in n["assets"]:
        check(Decimal(a["prior_depreciation"]) <= Decimal(a["amount"]), f"{where}/assets {a['code']} : amortissements > valeur")
    # Livraisons : chaque bon cite une vente qui le cite, chez le même client ; les bons d'une vente portent sa
    # quantité ; chaque article livré est au catalogue.
    sales = {s["id"]: s for s in n["sales"]}
    for note in n["deliveries"]:
        sale = sales.get(note["sale"])
        check(sale is not None and note["id"] in sale.get("deliveries", []) and sale["entity"] == note["entity"],
              f"{where}/deliveries {note['id']} : vente absente ou d'un autre client")
        check(note["date"].startswith(str(fy_year)), f"{where}/deliveries {note['id']} : date hors exercice {fy_year}")
        check(all(l["article"] in articles for l in note["lines"]), f"{where}/deliveries {note['id']} : article hors catalogue")
    for sale in sales.values():
        if sale.get("deliveries"):
            notes = [d for d in n["deliveries"] if d["sale"] == sale["id"]]
            check(sorted(d["id"] for d in notes) == sorted(sale["deliveries"]), f"{where}/sales {sale['ref']} : bons ≠ deliveries.json")
            delivered = sum(Decimal(str(l["quantity"])) for d in notes for l in d["lines"])
            check(delivered == Decimal(str(sale["lines"][0]["quantity"])), f"{where}/sales {sale['ref']} : quantité livrée ≠ facturée")
    # Aucun texte visible avec une année : les chargeurs décalent les dates, pas les libellés ni les numéros.
    year = re.compile(r"(?<!\d)20\d{2}(?!\d)")
    visible = ("label", "name", "program", "invoice_number", "description", "notes")

    def walk(node, path):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in visible and isinstance(value, str):
                    check(not year.search(value), f"{path} : année dans « {value} » (non décalée au chargement)")
                walk(value, path)
        elif isinstance(node, list):
            for value in node:
                walk(value, path)
    for name, data in n.items():
        walk(data, f"{where}/{name}.json")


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
    calendar()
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
