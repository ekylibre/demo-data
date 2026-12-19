"""Parcellaire, assolement et interventions des campagnes de la démo (J10, J12, P-12).

Entrées : `demo/` (formes TELEPAC, matériels, personnes) et `sources/`
(parcellaire.yml, articles.yml, itineraires/*.yml). Sortie : un `Agronomy`
déterministe que les émetteurs de chaque outil traduisent.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from pyproj import Geod
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry

from . import CAMPAIGNS, FARM_NAME, SEED
from .ids import slug
from .sources import Sources

PARIS = ZoneInfo("Europe/Paris")
_GEOD = Geod(ellps="WGS84")
WORKDAY_HOURS = 9  # au-delà, le chantier continue le jour ouvré suivant
CHUNK_HA = 25.0    # au-delà, un chantier est coupé en plusieurs interventions


def area_m2(geom: BaseGeometry) -> float:
    return abs(_GEOD.geometry_area_perimeter(geom)[0])


def rng(*key) -> random.Random:
    """Générateur reproductible propre à une clé (indépendant de l'ordre des tirages ailleurs)."""
    return random.Random(":".join(map(str, (SEED, *key))))


@dataclass
class Parcel:
    code: str
    name: str
    islet: int
    number: int
    town: str
    geom: Polygon | MultiPolygon
    area_m2: float
    crops: dict[int, str]

    @property
    def area_ha(self) -> float:
        return self.area_m2 / 10_000


@dataclass
class Equipment:
    code: str
    name: str
    nomen: str
    category: str | None
    born_on: str | None
    brand: str | None
    model: str | None


@dataclass
class Person:
    code: str
    name: str
    first_name: str
    last_name: str
    role: str
    email: str | None


@dataclass
class Article:
    code: str
    name: str
    kind: str
    unit: str
    price: float | None = None
    amm: str | None = None
    lexicon_ref: str | None = None
    supplier: str | None = None
    sale_price: float | None = None
    buyer: str | None = None
    sold: float | None = None


@dataclass
class Param:
    role: str               # target, input, output, tool, doer
    ref: str                # code du référentiel (parcelle, article, matériel, personne)
    quantity: float | None = None
    unit: str | None = None


@dataclass
class Intervention:
    code: str
    campaign: int
    crop: str
    procedure: str
    label: str
    periods: list[tuple[datetime, datetime]]
    params: list[Param]
    purposes: list[str] = field(default_factory=list)
    harvest: dict[str, float] = field(default_factory=dict)  # article → quantité totale (unité de l'article)

    @property
    def started_at(self) -> datetime:
        return self.periods[0][0]

    @property
    def stopped_at(self) -> datetime:
        return self.periods[-1][1]

    def targets(self) -> list[str]:
        return [p.ref for p in self.params if p.role == "target"]


@dataclass
class Agronomy:
    parcels: dict[str, Parcel]
    equipments: dict[str, Equipment]
    people: dict[str, Person]
    articles: dict[str, Article]
    crops: dict[str, dict]                 # code culture → itinéraire (nom, espèce, nature, étapes)
    interventions: list[Intervention]

    def harvest_totals(self) -> dict[tuple[int, str], float]:
        """(campagne, article) → quantité récoltée, dans l'unité de l'article."""
        totals: dict[tuple[int, str], float] = {}
        for i in self.interventions:
            for article, qty in i.harvest.items():
                totals[(i.campaign, article)] = totals.get((i.campaign, article), 0.0) + qty
        return totals

    def input_use(self) -> dict[tuple[int, str], float]:
        """(année civile, article) → quantité d'intrant utilisée, dans l'unité de l'article."""
        use: dict[tuple[int, str], float] = {}
        for i in self.interventions:
            areas = sum(self.parcels[t].area_ha for t in i.targets())
            for p in i.params:
                if p.role == "input":
                    key = (i.started_at.year, p.ref)
                    use[key] = use.get(key, 0.0) + p.quantity * areas
        return use


def build(src: Sources, sources_dir: Path) -> Agronomy:
    parcellaire = yaml.safe_load((sources_dir / "parcellaire.yml").read_text(encoding="utf-8"))
    articles_src = yaml.safe_load((sources_dir / "articles.yml").read_text(encoding="utf-8"))

    statement = src.telepac(parcellaire["source_year"])
    by_key = {(p.islet, p.number): p for p in statement.parcels}
    parcels = {}
    for p in parcellaire["parcels"]:
        tp = by_key[(p["islet"], p["parcel"])]
        crops = {int(y): c for y, c in p["crops"].items()}
        missing = [y for y in CAMPAIGNS if y not in crops]
        if missing:
            raise ValueError(f"{p['code']} : assolement manquant pour {missing}")
        parcels[p["code"]] = Parcel(code=p["code"], name=p["name"], islet=p["islet"], number=p["parcel"],
                                    town=statement.islet_towns[p["islet"]], geom=tp.geom,
                                    area_m2=round(area_m2(tp.geom), 1), crops=crops)

    equipments = {}
    for e in src.equipments:
        code = e["code"] or slug(e["name"])
        if code in equipments:
            raise ValueError(f"matériel en double : {code}")
        equipments[code] = Equipment(code=code, name=e["name"], nomen=e["nomen"], category=e["category"],
                                     born_on=e["born_on"], brand=e["brand"], model=e["model"])

    people = {w["code"]: Person(code=w["code"], name=w["name"], first_name=w["first_name"],
                                last_name=w["last_name"], role=w["kind"], email=w["email"])
              for w in src.workers}
    # J-3 : les associés sont ceux de ref/farm.yml (tiers d'alamano liés à la ferme, confirmés par David le
    # 19/12/2026 : Christian, Laurent et Dominique JOULIN). Une personne d'alamano du même nom devient associée ;
    # les autres associés sont ajoutés, code = initiales (complétées par le prénom si le code est pris).
    for a in associates(src):
        same = [p for p in people.values() if (p.first_name, p.last_name) == (a["first_name"], a["last_name"])]
        if same:
            same[0].role = "associate"
            continue
        code, k = a["first_name"][0] + a["last_name"][0], 1
        while code in people:
            k += 1
            code = a["first_name"][:k].upper() + a["last_name"][0]
        people[code] = Person(code=code, name=f"{a['first_name']} {a['last_name']}", first_name=a["first_name"],
                              last_name=a["last_name"], role="associate", email=None)
    # Aucun autre associé ni gérant : le gérant d'alamano reste dans l'équipe comme salarié.
    for p in people.values():
        if p.role in ("associate", "manager") and (p.first_name, p.last_name) not in {
                (a["first_name"], a["last_name"]) for a in associates(src)}:
            p.role = "permanent_worker"

    articles = {}
    for group in ("inputs", "harvests"):
        for code, a in articles_src[group].items():
            articles[code] = Article(code=code, **a)

    crops = {}
    for f in sorted((sources_dir / "itineraires").glob("*.yml")):
        it = yaml.safe_load(f.read_text(encoding="utf-8"))
        crops[it["crop"]] = it

    agro = Agronomy(parcels=parcels, equipments=equipments, people=people, articles=articles, crops=crops,
                    interventions=[])
    _check_references(agro)
    agro.interventions = _interventions(agro)
    return agro


def associates(src: Sources) -> list[dict]:
    """Associés du GAEC : tiers personnes d'alamano liés à la ferme par un lien de gestion (ref/farm.yml)."""
    return [{"first_name": e["first_name"], "last_name": e["last_name"]} for e in src.entities
            if e["linked_to"] == FARM_NAME and e["link"] == "management"]


def _check_references(agro: Agronomy) -> None:
    used = {c for p in agro.parcels.values() for y, c in p.crops.items() if y in CAMPAIGNS}
    missing = used - agro.crops.keys()
    if missing:
        raise ValueError(f"itinéraire manquant pour les cultures {sorted(missing)}")
    for crop, it in agro.crops.items():
        for s in it["steps"]:
            for t in s.get("tools", []):
                if t not in agro.equipments:
                    raise ValueError(f"{crop} : matériel inconnu {t}")
            for d in s.get("doers", []):
                if d not in agro.people:
                    raise ValueError(f"{crop} : personne inconnue {d}")
            for io in s.get("inputs", []) + s.get("outputs", []):
                if io["article"] not in agro.articles:
                    raise ValueError(f"{crop} : article inconnu {io['article']}")


def _applies(step: dict, parcel: Parcel, campaign: int, index: int, crop: str) -> bool:
    when = step.get("when")
    first_year = parcel.crops.get(campaign - 1) != crop
    if when == "first_year" and not first_year:
        return False
    if when == "established" and first_year:
        return False
    share = step.get("share", 1.0)
    return share >= 1.0 or rng("share", parcel.code, campaign, crop, index).random() < share


def _chunks(parcels: list[Parcel]) -> list[list[Parcel]]:
    out, cur, ha = [], [], 0.0
    for p in sorted(parcels, key=lambda p: p.code):
        if cur and ha + p.area_ha > CHUNK_HA:
            out.append(cur)
            cur, ha = [], 0.0
        cur.append(p)
        ha += p.area_ha
    if cur:
        out.append(cur)
    return out


def _window(step: dict, campaign: int) -> tuple[date, date]:
    year = campaign + step.get("year", 0)
    start, stop = (date(year, *map(int, str(s).split("-"))) for s in step["window"])
    return start, stop


def _workdays(start: date, hours: float, first_hour: int = 8) -> list[tuple[datetime, datetime]]:
    """Découpe un chantier en périodes d'au plus WORKDAY_HOURS par jour ouvré, à partir de 8 h (heure de Paris)."""
    periods, left, day = [], hours, start
    while left > 0:
        if day.weekday() < 6:  # pas le dimanche
            h = min(left, WORKDAY_HOURS)
            begin = datetime.combine(day, time(first_hour), PARIS)
            periods.append((begin, begin + timedelta(minutes=round(h * 60))))
            left -= h
        day += timedelta(days=1)
    return periods


def _interventions(agro: Agronomy) -> list[Intervention]:
    out: list[Intervention] = []
    for campaign in CAMPAIGNS:
        for crop, it in sorted(agro.crops.items()):
            growers = [p for p in agro.parcels.values() if p.crops.get(campaign) == crop]
            if not growers:
                continue
            for index, step in enumerate(it["steps"]):
                concerned = [p for p in growers if _applies(step, p, campaign, index, crop)]
                if not concerned:
                    continue
                start, stop = _window(step, campaign)
                span = (stop - start).days
                r = rng("date", campaign, crop, index)
                day = start + timedelta(days=r.randint(0, max(0, span // 2)))
                for n, chunk in enumerate(_chunks(concerned)):
                    out.append(_intervention(agro, campaign, crop, index, n, step, chunk, min(day, stop)))
                    day = out[-1].stopped_at.date() + timedelta(days=1)
    out.sort(key=lambda i: (i.started_at, i.code))
    return out


def _intervention(agro, campaign, crop, index, n, step, chunk, day) -> Intervention:
    area_ha = sum(p.area_ha for p in chunk)
    hours = max(1.0, round(step.get("hours_per_ha", 0.5) * area_ha * 4) / 4)
    periods = _workdays(day, hours)
    params = [Param("target", p.code, round(p.area_m2, 1), "square_meter") for p in chunk]
    params += [Param("input", i["article"], float(i["dose"]), i["unit"]) for i in step.get("inputs", [])]
    harvest = {}
    for o in step.get("outputs", []):
        total = 0.0
        for p in chunk:
            y = o["yield"] * (1 + rng("yield", p.code, campaign, crop, index).uniform(-o["spread"], o["spread"]))
            total += y * p.area_ha
        mean = round(total / area_ha, 1)
        params.append(Param("output", o["article"], mean, o["unit"]))
        harvest[o["article"]] = round(total, 2)  # quintaux ou tonnes : l'unité de rendement suit celle de l'article
    params += [Param("tool", t) for t in step.get("tools", [])]
    params += [Param("doer", d) for d in step.get("doers", [])]
    code = f"INT-{campaign}-{crop}-{index:02d}-{n}"
    return Intervention(code=code, campaign=campaign, crop=crop, procedure=step["procedure"], label=step["label"],
                        periods=periods, params=params, purposes=step.get("purposes", []), harvest=harvest)
