"""Émetteur Fourmy (format `fourmy-fixture/1`, conception §7.1).

Écrit `fourmy/gaec-joulin.json` au format `FixtureFile` de
`packages/db/src/fixtures.ts`, tables dans l'ordre de chargement, identifiants =
UUID v5 du référentiel. `meta.dateColumns` et `meta.yearColumns` listent ce que
le chargeur décale (P-3) ; les interventions postérieures à l'instant du
chargement deviennent prévues (P-4) au chargement, pas ici.

Section `upserts` (hors `tables`) : lignes que le chargeur générique (`INSERT … ON CONFLICT (id)`) ne
peut pas prendre, appliquées par le chargeur de démo sur leur clé (`meta.upserts`) : le siège, créé par
Fourmy avec la ferme (déclencheur `farms_create_hq`, identifiant aléatoire), est complété ; les fiches
sol (`parcel_soils`) n'ont pas de colonne `id`. Un chargeur qui ne connaît pas cette section l'ignore.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import shapely
import yaml
from shapely.geometry import MultiPolygon, Polygon

from . import CAMPAIGNS, FARM_CODE, FARM_NAME, REFERENCE_YEAR
from .agronomy import PARIS, Agronomy
from .emit_ref import HQ_INSEE, HQ_LOCATION, fr_vat_number
from .ids import Registry, uid
from .sources import Sources
from .tracks import POWERED, track

FORMAT = "fourmy-fixture/1"
CREATED = "2026-01-01T00:00:00+01:00"  # horodatage de création des objets de référence (décalé au chargement)
UNITS = {"kilogram": "Kilogramme", "liter": "Litre", "ton": "Tonne", "quintal": "Quintal"}
EQUIPMENT_KINDS = {"tractor": "tractor", "forager": "self_propelled_equipment", "reaper": "self_propelled_equipment"}
MACHINERY = {"TRACTEUR", "MATERIEL DE PLANTATION", "TRAVAIL DU SOL", "EPANDAGE / PULVERISATION", "RECOLTE",
             "TRANSPORT", "ENTRETIEN", "ELEVAGE"}
VINE_ONLY = {"grape_reaper", "grape_trailer", "wine_press", "hand_drawn", "corker"}
REF_TYPES = {"target": "land_parcel", "input": "article", "output": "article", "tool": "equipment", "doer": "person"}
STORE = "S05_D06"  # Aire de stockage fourrage et matériel : lieu des mouvements de stock
TRACKED_CAMPAIGN = REFERENCE_YEAR
POSITIONS_FILE = "positions.csv"
MINI_POSITIONS = 300
POSITION_COLUMNS = ["binding_id", "time", "lon", "lat", "speed", "heading", "working"]
COMPLEMENTS = Path(__file__).resolve().parent.parent / "sources" / "fourmy.yml"
PHOTOS = COMPLEMENTS.parent / "photos"
MAX_PHOTO_BYTES = 2 * 1024 * 1024  # person_photos.size (Fourmy, migration 0045)
UPSERT_KEYS = {"farm_sites": ["farm_id", "is_headquarters"], "parcel_soils": ["land_parcel_id"]}

DATE_COLUMNS = {
    "farms": ["created_at", "updated_at"],
    "campaigns": ["starts_on", "stops_on", "created_at", "updated_at"],
    "activities": ["created_at", "updated_at"],
    "land_parcels": ["created_at", "updated_at"],
    "land_parcel_versions": ["valid"],
    "productions": ["created_at", "updated_at"],
    "places": ["created_at", "updated_at"],
    "place_versions": ["valid"],
    "equipments": ["created_at", "updated_at"],
    "articles": ["created_at", "updated_at"],
    "lots": ["created_at", "updated_at"],
    "people": ["created_at", "updated_at"],
    "interventions": ["started_at", "stopped_at", "created_at", "updated_at"],
    "intervention_periods": ["started_at", "stopped_at"],
    "stock_movements": ["occurred_at", "created_at"],
    "tracker_bindings": ["valid"],
    "positions": ["time"],  # fichier POSITIONS_FILE
}
YEAR_COLUMNS = {"campaigns": ["year"]}


def iso(dt: datetime) -> str:
    return dt.isoformat()


def ewkt(geom, multi: bool = True) -> str:
    if multi and isinstance(geom, Polygon):
        geom = MultiPolygon([geom])
    if not multi and isinstance(geom, MultiPolygon):
        geom = max(geom.geoms, key=lambda g: g.area)
    return f"SRID=4326;{shapely.to_wkt(shapely.set_precision(geom, 1e-8), rounding_precision=8, trim=True)}"


def tstzrange(start: datetime, stop: datetime | None = None) -> str:
    def fmt(dt: datetime) -> str:
        return '"' + dt.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%d %H:%M:%S+00") + '"'
    return f"[{fmt(start)},{fmt(stop) if stop else ''})"


def build(agro: Agronomy, src: Sources, reg: Registry, mini: bool = False) -> tuple[dict, list[dict]]:
    """Rend la fixture (sans les positions) et les positions GPS, écrites à part (`POSITIONS_FILE`) : la table
    `positions` n'a pas de colonne `id`, `loadFixture` ne sait pas la charger ; le chargeur de démo la lit par COPY."""
    farm_id = reg.add("ferme", FARM_CODE, FARM_NAME)
    base = {"farm_id": farm_id, "created_at": CREATED, "updated_at": CREATED}
    t: dict[str, list[dict]] = {}
    if mini:
        # Dix chantiers de la campagne en cours (traces GPS, et selon la date du chargement, à venir) et leurs parcelles.
        current = [i for i in agro.interventions if i.campaign == REFERENCE_YEAR]
        interventions = current[::max(1, len(current) // 10)][:10]
        codes = {c for i in interventions for c in i.targets()}
        parcels = {k: v for k, v in agro.parcels.items() if k in codes}
    else:
        parcels, interventions = agro.parcels, agro.interventions

    extra = yaml.safe_load(COMPLEMENTS.read_text(encoding="utf-8"))
    company = src.manifest["company"]
    naf = str(company["activity_code"])
    siret = str(company["siret"])
    # TVA de ref/farm.yml (clé calculée depuis le SIREN) : celle du manifeste d'alamano (FR17…) est fausse.
    t["farms"] = [{"id": farm_id, "name": FARM_NAME, "legal_name": FARM_NAME, "legal_form": "gaec",
                   "siret": siret, "pacage": src.telepac(REFERENCE_YEAR).pacage,
                   "vat_number": fr_vat_number(siret[:9]), "naf_code": f"{naf[:2]}.{naf[2:]}",
                   "created_at": CREATED, "updated_at": CREATED}]
    t["campaigns"] = [{"id": reg.add("campagne", f"CAMP-{y}", f"Campagne {y}"), "year": y,
                       "starts_on": f"{y}-01-01", "stops_on": f"{y}-12-31", **base} for y in CAMPAIGNS]

    # Une activité par culture de la rotation (code PAC, culture du référentiel phyto de Fourmy).
    t["activities"] = []
    for crop in sorted({p.crops[y] for p in parcels.values() for y in CAMPAIGNS}):
        it = agro.crops[crop]
        t["activities"].append({"id": reg.add("activite", f"ACT-{crop}", it["name"]), "name": it["name"],
                                "family": "plant_farming", "reference": it["lexicon_production"],
                                "cultivation": it["species"],
                                "color": None, "suspended": False, "deduced": False, "crop_code": it["phyto_crop"],
                                "cap_code": crop, **base})

    first = datetime(CAMPAIGNS[0] - 1, 1, 1, tzinfo=PARIS)  # les semis d'automne de la première campagne
    t["land_parcels"], t["land_parcel_versions"], t["productions"] = [], [], []
    for p in parcels.values():
        pid = reg.add("parcelle", f"PARC-{p.code}", p.name)
        t["land_parcels"].append({"id": pid, "name": p.name, **base})
        t["land_parcel_versions"].append({"id": uid(f"PARC-{p.code}-V1"), "land_parcel_id": pid,
                                          "shape": ewkt(p.geom), "area_m2": p.area_m2,
                                          "pac_islet": f"{p.islet}", "viti": None, "valid": tstzrange(first)})
        for y in CAMPAIGNS:
            it = agro.crops[p.crops[y]]
            # Productions réelles (declared false) : pour Fourmy, « déclarée » veut dire culture passée sans
            # intervention, écartée de la culture en place (fourmy_production_at) ; l'IFT des traitements ne
            # trouvait alors aucune culture (retours de test, 04/12/2026).
            t["productions"].append({"id": reg.add("production", f"CULT-{p.code}-{y}", f"{it['name']} {y} {p.name}"),
                                     "campaign_id": uid(f"CAMP-{y}"), "land_parcel_id": pid, "nature": it["nature"],
                                     "species": it["species"], "cultivation": it["species"],
                                     "activity_id": uid(f"ACT-{p.crops[y]}"), "declared": False,
                                     "cultivation_mode": "open_field", **base})

    t["places"], t["place_versions"] = [], []
    since = datetime(2015, 1, 1, tzinfo=PARIS)
    for z in src.zones.values():
        kind = _place_kind(z)
        if kind is None:
            continue
        zid = reg.add("lieu", f"LIEU-{z['code']}", z["name"])
        t["places"].append({"id": zid, "name": z["name"].strip("'").replace("''", "'"), **base})
        t["place_versions"].append({"id": uid(f"LIEU-{z['code']}-V1"), "place_id": zid, "kind": kind,
                                    "footprint": ewkt(z["geom"], multi=False), "height_m": None,
                                    "source": "ekylibre", "valid": tstzrange(since)})
    t["containers"], t["container_versions"] = [], []

    t["equipments"] = []
    for e in agro.equipments.values():
        if e.category not in MACHINERY or e.nomen in VINE_ONLY:
            continue
        kind = EQUIPMENT_KINDS.get(e.nomen, "trailed_equipment")
        t["equipments"].append({"id": reg.add("materiel", f"MAT-{e.code}", e.name), "kind": kind, "name": e.name,
                                "state": "active", "brand": e.brand, "model": e.model,
                                "year": int(e.born_on[:4]) if e.born_on else None,
                                "meter_unit": "hours" if kind != "trailed_equipment" else None,
                                "avatar": extra["avatars"].get(e.code),
                                "external_ids": {"ekylibre": e.code}, **base})
    known_equipment = {r["id"] for r in t["equipments"]}

    t["articles"], t["lots"] = [], []
    for a in agro.articles.values():
        aid = reg.add("article", f"ART-{a.code}", a.name)
        t["articles"].append({"id": aid, "amm": a.amm, "kind": a.kind, "name": a.name,
                              "unit": UNITS.get(a.unit, a.unit), "custom": None, "lexicon_ref": a.lexicon_ref, **base})
        years = CAMPAIGNS if a.kind == "harvest" else [None]
        for y in years:
            code = f"LOT-{a.code}" + (f"-{y}" if y else "")
            t["lots"].append({"id": reg.add("lot", code, f"{a.name} {y or ''}".strip()), "code": code,
                              "attrs": None, "article_id": aid, **base})
    t["lot_lineage"] = []

    # Photos avant les personnes (people.photo_id → person_photos).
    t["person_photos"] = [_photo(code, extra["photos"][code], farm_id) for code in agro.people if code in extra["photos"]]
    t["people"] = [{"id": reg.add("personne", f"PERS-{p.code}", p.name), "name": p.name, "first_name": p.first_name,
                    "last_name": p.last_name, "active": True, "user_id": None, "external_ids": {"ekylibre": p.code},
                    "photo_id": uid(f"PHOTO-{p.code}") if p.code in extra["photos"] else None,
                    **base} for p in agro.people.values()]

    t["interventions"], t["intervention_periods"], t["intervention_parameters"] = [], [], []
    t["stock_movements"] = []
    store = uid(f"LIEU-{STORE}")
    for i in interventions:
        iid = reg.add("intervention", i.code, i.label)
        stamp = iso(i.stopped_at)
        t["interventions"].append({"id": iid, "notes": i.label, "origin": "import", "status": "done",
                                   "purposes": i.purposes, "client_id": None, "procedure": i.procedure,
                                   "staffing": "free", "affects_stock": True, "period_precision": "time",
                                   "started_at": iso(i.started_at), "stopped_at": stamp,
                                   "farm_id": farm_id, "created_at": stamp, "updated_at": stamp})
        for n, (a, b) in enumerate(i.periods):
            t["intervention_periods"].append({"id": uid(f"{i.code}-P{n}"), "intervention_id": iid,
                                              "started_at": iso(a), "stopped_at": iso(b), "crew_id": None})
        area_ha = sum(parcels[c].area_ha for c in i.targets())
        for n, p in enumerate(i.params):
            ref_id = _ref_id(p)
            if p.role == "tool" and ref_id not in known_equipment:
                continue
            zone = ewkt(parcels[p.ref].geom) if p.role == "target" else None
            t["intervention_parameters"].append({"id": uid(f"{i.code}-{p.role}-{n}"), "intervention_id": iid,
                                                 "role": p.role, "ref_type": REF_TYPES[p.role], "ref_id": ref_id,
                                                 "quantity": p.quantity, "unit": p.unit, "attrs": None,
                                                 "working_zone": zone, "crew_id": None})
            if p.role == "input":
                t["stock_movements"].append(_movement(f"{i.code}-{n}", farm_id, f"LOT-{p.ref}", store,
                                                      -round(p.quantity * area_ha, 3), agro.articles[p.ref].unit,
                                                      "intervention", iid, i.started_at))
        for article, qty in i.harvest.items():
            t["stock_movements"].append(_movement(f"{i.code}-H-{article}", farm_id, f"LOT-{article}-{i.campaign}",
                                                  store, round(qty, 3), agro.articles[article].unit, "intervention",
                                                  iid, i.stopped_at))
    t["stock_movements"] += _purchases(agro, farm_id, store, interventions)

    t["tracker_bindings"], positions = [], []
    positions = _tracks(agro, src, farm_id, interventions, known_equipment, t)
    if mini:
        positions = positions[:MINI_POSITIONS]

    t = {k: sorted(v, key=_sort_key(k)) for k, v in t.items()}
    upserts = {"farm_sites": [_headquarters(src, farm_id)],
               "parcel_soils": _soils(src, extra, farm_id, parcels)}
    return {
        "meta": {
            "label": "gaec-joulin",
            "description": "GAEC JOULIN, démo unifiée (ekylibre/demo-data, CC-BY-SA 4.0) : "
                           f"campagnes {CAMPAIGNS[0]} à {CAMPAIGNS[-1]}, année de référence {REFERENCE_YEAR}",
            "format": FORMAT,
            "exportedAt": CREATED,
            "farmId": farm_id,
            "referenceYear": REFERENCE_YEAR,
            "dateColumns": DATE_COLUMNS,
            "yearColumns": YEAR_COLUMNS,
            "positionsFile": POSITIONS_FILE,
            "expected": {"counts": {**{k: len(v) for k, v in t.items()}, "positions": len(positions)},
                         "phytoRowsByYear": _phyto_rows(t)},
            "upserts": {k: {"key": UPSERT_KEYS[k], "count": len(v)} for k, v in upserts.items()},
        },
        "tables": t,
        "upserts": upserts,
    }, positions


def _photo(code: str, name: str, farm_id: str) -> dict:
    """Photo d'une personne : octets en hexadécimal bytea (« \\x… »), relus par json_populate_recordset."""
    data = (PHOTOS / name).read_bytes()
    if data[:3] != b"\xff\xd8\xff" or len(data) > MAX_PHOTO_BYTES:
        raise ValueError(f"photo {name} : JPEG de moins de 2 Mio attendu")
    return {"id": uid(f"PHOTO-{code}"), "farm_id": farm_id, "media_type": "image/jpeg", "bytes": "\\x" + data.hex(),
            "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "created_at": CREATED}


def _headquarters(src: Sources, farm_id: str) -> dict:
    """Siège : adresse de ref/farm.yml et position géocodée une fois (emit_ref.HQ_LOCATION)."""
    mail = src.manifest["company"]["addresses"]["mail"]
    return {"farm_id": farm_id, "name": "Siège", "is_headquarters": True,
            "address_line1": mail["line_4"].capitalize(), "address_line2": None,
            "postal_code": mail["line_6"].split()[0], "city": " ".join(mail["line_6"].split()[1:]),
            "insee_code": HQ_INSEE, "location": f"SRID=4326;POINT({HQ_LOCATION['lon']} {HQ_LOCATION['lat']})",
            "location_source": "geocoded", "geocode_score": 0.946, "geocode_type": "housenumber"}


def _soils(src: Sources, extra: dict, farm_id: str, parcels: dict) -> list[dict]:
    """Fiche sol de chaque parcelle : nature de sol d'alamano (par code de zone) → type du référentiel."""
    natures = {r["Code"]: r["Soil nature"] for r in src.csv("cultivable_zones.csv")}  # formes non requises
    out = []
    for code in sorted(parcels):
        nature = natures.get(code)
        if nature not in extra["soil_types"]:
            raise ValueError(f"parcelle {code} : nature de sol {nature!r} sans type du référentiel")
        out.append({"land_parcel_id": uid(f"PARC-{code}"), "farm_id": farm_id, "taw_mm": None, "irrigated": False,
                    "soil_type": extra["soil_types"][nature], "soil_type_region": extra["soil_region"],
                    "rooting_depth_cm": None, "water_source_id": None})
    return out


def _ref_id(p) -> str:
    prefix = {"target": "PARC", "input": "ART", "output": "ART", "tool": "MAT", "doer": "PERS"}[p.role]
    return uid(f"{prefix}-{p.ref}")


def _movement(key, farm_id, lot, place, qty, unit, cause, iid, at) -> dict:
    return {"id": uid(f"MVT-{key}"), "farm_id": farm_id, "lot_id": uid(lot), "place_id": place,
            "container_id": None, "quantity": qty, "unit": UNITS.get(unit, unit), "cause": cause,
            "intervention_id": iid, "occurred_at": iso(at), "created_at": iso(at)}


def _purchases(agro: Agronomy, farm_id, store, interventions) -> list[dict]:
    """Entrées en stock des intrants achetés : une livraison par article et par mois d'usage, 10 jours avant."""
    from datetime import timedelta
    need: dict[tuple[str, int, int], tuple[float, datetime]] = {}
    for i in interventions:
        area_ha = sum(agro.parcels[c].area_ha for c in i.targets())
        for p in i.params:
            a = agro.articles[p.ref] if p.role == "input" else None
            if a is None or a.price is None:
                continue
            key = (p.ref, i.started_at.year, i.started_at.month)
            qty, first = need.get(key, (0.0, i.started_at))
            need[key] = (qty + p.quantity * area_ha, min(first, i.started_at))
    out = []
    for (code, y, m), (qty, first) in sorted(need.items()):
        out.append(_movement(f"ACH-{code}-{y}-{m:02d}", farm_id, f"LOT-{code}", store, round(qty, 3),
                             agro.articles[code].unit, "purchase", None, first - timedelta(days=10)))
    return out


def _tracks(agro, src, farm_id, interventions, known_equipment, t) -> list[dict]:
    home = src.geolocations.get("TRAC_745")
    bindings: dict[str, str] = {}
    seen: set[tuple[str, str]] = set()
    positions: list[dict] = []
    since = datetime(CAMPAIGNS[0] - 1, 1, 1, tzinfo=PARIS)
    for i in interventions:
        if i.campaign != TRACKED_CAMPAIGN:
            continue
        fixes = track(agro, i, home)
        if not fixes:
            continue
        unit = next(p.ref for p in i.params if p.role == "tool" and agro.equipments[p.ref].nomen in POWERED)
        if uid(f"MAT-{unit}") not in known_equipment:
            continue
        if unit not in bindings:
            bindings[unit] = reg_id = uid(f"TRACEUR-{unit}")
            t["tracker_bindings"].append({"id": reg_id, "farm_id": farm_id, "equipment_id": uid(f"MAT-{unit}"),
                                          "source": "traccar", "device_id": f"demo-{unit.lower()}",
                                          "valid": tstzrange(since)})
        for f in fixes:
            stamp = iso(f.at)
            if (unit, stamp) in seen:
                continue
            seen.add((unit, stamp))
            positions.append({"binding_id": bindings[unit], "time": stamp, "lon": f.lon, "lat": f.lat,
                              "speed": f.speed_kmh, "heading": f.heading, "working": f.working})
    return sorted(positions, key=lambda r: (r["binding_id"], r["time"]))


def _place_kind(z: dict) -> str | None:
    if z["nature"] == "building":
        return "building"
    if z["nature"] == "building_division":
        name = z["name"].lower()
        return "storage" if ("silo" in name or "stockage" in name or "fumière" in name) else "room"
    return None


def _phyto_rows(t) -> dict[str, int]:
    phyto = {r["id"] for r in t["articles"] if r["kind"] == "phyto"}
    started = {r["id"]: r["started_at"][:4] for r in t["interventions"]}
    out: dict[str, int] = {}
    for p in t["intervention_parameters"]:
        if p["role"] == "input" and p["ref_id"] in phyto:
            y = started[p["intervention_id"]]
            out[y] = out.get(y, 0) + 1
    return dict(sorted(out.items()))


def _sort_key(table):
    return lambda r: r["id"]
