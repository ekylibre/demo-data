"""Lecture de `demo/` (source first_run Ekylibre, inchangée).

Chaque lecteur rend des structures simples (dict, dataclass, géométries shapely
en WGS 84). Les encodages d'origine sont respectés : CSV alamano en UTF-8,
TELEPAC et Istea en ISO-8859-1.
"""
from __future__ import annotations

import csv
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from functools import cached_property
from pathlib import Path

import shapefile
import yaml
from pyproj import Transformer
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, shape
import shapely
from shapely.ops import unary_union

TELEPAC_NS = {"t": "urn:x-telepac:fr.gouv.agriculture.telepac:echange-producteur",
              "gml": "http://www.opengis.net/gml"}
_L93_TO_WGS84 = Transformer.from_crs("EPSG:2154", "EPSG:4326", always_xy=True)


def dec(value: str | None) -> Decimal | None:
    """« 1,4 » ou « 1.4 » → Decimal ; vide → None."""
    if value is None:
        return None
    value = value.strip().replace(" ", "").replace(" ", "").replace(",", ".")
    return Decimal(value) if value else None


def fr_date(value: str) -> date:
    return datetime.strptime(value.strip(), "%d/%m/%Y").date()


def iso_date(value: str) -> date:
    return date.fromisoformat(value.strip())


@dataclass
class TelepacParcel:
    islet: int
    number: int
    crop_code: str
    organic: bool
    geom: Polygon | MultiPolygon


@dataclass
class TelepacStatement:
    year: int
    pacage: str
    holder: str
    islets: dict[int, Polygon | MultiPolygon] = field(default_factory=dict)
    islet_towns: dict[int, str] = field(default_factory=dict)
    parcels: list[TelepacParcel] = field(default_factory=list)


@dataclass
class IsteaLine:
    on: date
    journal: str
    entry: str
    entry_label: str
    account: str
    label: str
    debit: Decimal
    credit: Decimal


class Sources:
    """Accès paresseux aux fichiers de `demo/`."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.alamano = self.root / "alamano"

    # -- génériques -----------------------------------------------------------------------------
    def csv(self, name: str, sep: str = ",") -> list[dict[str, str]]:
        with open(self.alamano / name, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f, delimiter=sep))
        return [{(k or "").strip(): (v or "").strip() for k, v in r.items() if k is not None} for r in rows]

    def shapes(self, rel: str) -> list[tuple[dict, object]]:
        r = shapefile.Reader(str(self.alamano / rel))
        return [(rec.as_dict(), shape(shp.__geo_interface__)) for rec, shp in zip(r.records(), r.shapes())
                if shp.shapeType != shapefile.NULL]

    @cached_property
    def manifest(self) -> dict:
        # Le manifeste contient des tabulations avant certains commentaires (tolérées par Ruby, pas par PyYAML).
        text = (self.root / "manifest.yml").read_text(encoding="utf-8").replace("\t", " ")
        return yaml.safe_load(text)

    # -- parcellaire ----------------------------------------------------------------------------
    @cached_property
    def cultivable_zones(self) -> dict[str, dict]:
        """Zones cultivables ZCnn : nom, sol, propriétaire, géométrie WGS 84 (formes de même code réunies)."""
        geoms: dict[str, list] = {}
        for rec, geom in self.shapes("georeadings/cultivable_zones"):
            geoms.setdefault(rec["number"], []).append(geom.buffer(0))
        zones = {}
        for r in self.csv("cultivable_zones.csv"):
            code = r["Code"]
            if code not in geoms:
                raise ValueError(f"zone cultivable {code} sans forme dans georeadings/cultivable_zones.shp")
            zones[code] = {"code": code, "name": r["Name"], "soil": r["Soil nature"] or None,
                           "owner": r["Owner"] or None, "geom": unary_union(geoms[code])}
        return dict(sorted(zones.items()))

    @cached_property
    def zones(self) -> dict[str, dict]:
        """Bâtiments et lieux (zones.csv + zones.shp) ; seuls ceux qui ont une forme sont gardés."""
        geoms = {rec["number"]: shapely.set_precision(geom.buffer(0), 1e-8) for rec, geom in self.shapes("georeadings/zones")}
        out = {}
        for r in self.csv("zones.csv"):
            if r["Code"] in geoms:
                out[r["Code"]] = {"code": r["Code"], "name": r["Name"], "nature": r["Nature"],
                                  "group": r["Code groupe"] or None, "description": r["Description"] or None,
                                  "geom": geoms[r["Code"]]}
        return out

    def telepac(self, year: int) -> TelepacStatement:
        tree = ET.parse(self.root / "telepac" / str(year) / "statement.xml")  # déclare ISO-8859-1
        prod = tree.getroot().find("t:producteur", TELEPAC_NS)
        holder = prod.findtext("t:demandeur/t:identification-societe/t:exploitation", "", TELEPAC_NS)
        st = TelepacStatement(year=year, pacage=prod.get("numero-pacage"), holder=holder)
        for ilot in prod.iterfind("t:rpg/t:ilot", TELEPAC_NS):
            n = int(ilot.get("numero-ilot"))
            st.islets[n] = _gml_geom(ilot.find("t:geometrie", TELEPAC_NS))
            st.islet_towns[n] = ilot.findtext("t:commune", "", TELEPAC_NS)
            for p in ilot.iterfind("t:parcelles/t:parcelle", TELEPAC_NS):
                d = p.find("t:descriptif-parcelle", TELEPAC_NS)
                bio = d.find("t:agri-bio", TELEPAC_NS)
                st.parcels.append(TelepacParcel(
                    islet=n, number=int(d.get("numero-parcelle")),
                    crop_code=d.findtext("t:culture-principale/t:code-culture", "", TELEPAC_NS),
                    organic=bio is not None and bio.get("conduite-bio") == "true",
                    geom=_gml_geom(p.find("t:geometrie", TELEPAC_NS))))
        return st

    # -- moyens ---------------------------------------------------------------------------------
    @cached_property
    def equipments(self) -> list[dict]:
        """equipments.csv : les lignes sans nom ouvrent une catégorie (« TRACTEUR », « CUVE / SILO »…)."""
        out, category = [], None
        for r in self.csv("equipments.csv"):
            if not r["nom"]:
                category = r["variant nomen"] or category
                continue
            out.append({"name": r["nom"], "nomen": r["variant nomen"], "code": r["code"] or None,
                        "place": r["code place"] or None, "born_on": r["date naissance"] or None,
                        "brand": r["marque"] or None, "model": r["modèle"] or None, "category": category})
        return out

    @cached_property
    def workers(self) -> list[dict]:
        return [{"name": r["nom"], "first_name": r["First name"], "last_name": r["Last name"],
                 "kind": r["lexicon worker reference"], "code": r["code"], "born_on": r["date naissance"],
                 "email": r["user email"] or None, "contract": r["lexicon contract reference"] or None}
                for r in self.csv("workers.csv")]

    @cached_property
    def matters(self) -> list[dict]:
        out, category = [], None
        for r in self.csv("matters.csv"):
            if not r["nom"]:
                category = r["variant_nomen"] or category
                continue
            out.append({"name": r["nom"], "nomen": r["variant_nomen"], "code": r["code produit"] or None,
                        "variety": r["variété"] or None, "derivative": r["dérivé"] or None,
                        "unit_price": dec(r["prix unitaire"]), "unit": r["unité"] or None, "category": category})
        return out

    @cached_property
    def entities(self) -> list[dict]:
        out = []
        for r in self.csv("entities.csv"):
            person = r["Type"] == "person"
            name = f"{r['Prénom']} {r['Nom']}".strip() if person else r["Nom"]
            out.append({"name": " ".join(name.split()), "first_name": r["Prénom"] or None, "last_name": r["Nom"],
                        "kind": r["Type"], "client": r["Client CC"] == "411", "supplier": r["Fournisseur CC"] == "401",
                        "address": r["Adresse"] or None, "postal_code": r["code postal"] or None,
                        "city": r["Ville"] or None, "phone": r["Telephone"] or None, "email": r["email"] or None,
                        "link": r["Lien"] or None, "linked_to": r["Nom entité"] or None, "siren": r["SIREN"] or None,
                        "vat": r["TVA"] or None})
        return out

    # -- trajets --------------------------------------------------------------------------------
    @cached_property
    def rides(self) -> list[dict]:
        out = []
        for rec, geom in self.shapes("rides/rides"):
            out.append({"id": rec["id"], "nature": rec["nature"], "start": rec["start"], "hour": rec["hour_start"],
                        "duration_s": int(rec["duration"]), "tractor": rec["tractor"], "tool": rec["tool"] or None,
                        "geom": LineString(geom.coords) if not isinstance(geom, LineString) else geom})
        return out

    @cached_property
    def geolocations(self) -> dict[str, Point]:
        return {rec["number"]: geom for rec, geom in self.shapes("georeadings/geolocations")}

    # -- comptabilité ---------------------------------------------------------------------------
    def istea(self, name: str = "journal_entries.TXT") -> list[IsteaLine]:
        """Export d'écritures Istea (colonnes : voir BordeauxSciencesAgro::Istea::JournalEntriesExchanger)."""
        out = []
        with open(self.root / "istea" / name, newline="", encoding="iso-8859-1") as f:
            for row in csv.reader(f, delimiter=";"):
                if len(row) < 20 or not row[2]:
                    continue
                debit, credit = dec(row[18]) or Decimal(0), dec(row[19]) or Decimal(0)
                if debit < 0:
                    debit, credit = Decimal(0), credit - debit
                if credit < 0:
                    debit, credit = debit - credit, Decimal(0)
                out.append(IsteaLine(on=fr_date(row[2]), journal=row[1], entry=row[3], entry_label=row[4],
                                     account=row[6], label=row[17] or row[4], debit=debit, credit=credit))
        return out


    @cached_property
    def istea_labels(self) -> dict[str, str]:
        """Intitulés des comptes Istea (fichiers de balance : date ; compte ; intitulé ; …), le plus récent gagne."""
        labels: dict[str, tuple[date, str]] = {}
        for path in sorted((self.root / "istea").glob("*BAL*.TXT")) + [self.root / "istea" / "balance.TXT",
                                                                         self.root / "istea" / "balance_2016_2018.TXT"]:
            if not path.exists():
                continue
            with open(path, newline="", encoding="iso-8859-1") as f:
                for row in csv.reader(f, delimiter=";"):
                    if len(row) > 2 and row[1].strip() and "/" in row[0]:
                        on, code, label = fr_date(row[0]), row[1].strip(), " ".join(row[2].split())
                        if code not in labels or labels[code][0] <= on:
                            labels[code] = (on, label)
        return {code: label for code, (_, label) in labels.items()}


def _gml_geom(node) -> Polygon | MultiPolygon:
    """Polygone GML 2 (outer/inner boundaries) en Lambert 93 → shapely WGS 84."""
    polys = []
    for poly in node.iter(f"{{{TELEPAC_NS['gml']}}}Polygon"):
        outer = _ring(poly.find("gml:outerBoundaryIs/gml:LinearRing/gml:coordinates", TELEPAC_NS))
        inners = [_ring(c) for c in poly.findall("gml:innerBoundaryIs/gml:LinearRing/gml:coordinates", TELEPAC_NS)]
        polys.append(Polygon(outer, inners).buffer(0))
    geom = polys[0] if len(polys) == 1 else MultiPolygon(polys)
    # Grille de 1e-8 degré (≈ 1 mm) : mêmes coordonnées quelle que soit la machine (GEOS, PROJ).
    return shapely.set_precision(shapely.transform(geom, _L93_TO_WGS84.transform, interleaved=False), 1e-8)


def _ring(node) -> list[tuple[float, float]]:
    return [tuple(map(float, xy.split(","))) for xy in node.text.split()]
