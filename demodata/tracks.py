"""Traces GPS de démonstration (F7) : allers-retours sur les parcelles, au pas fixe.

Les trajets d'alamano (`rides/`) ne couvrent qu'1 km en 2022-2023. Pour le
rejeu 2D/3D de Fourmy, chaque chantier mécanisé de la dernière campagne reçoit
une trace synthétique : transit depuis la ferme, passes parallèles espacées de
la largeur de l'outil, retour. Déterministe (pas d'aléa).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from pyproj import Transformer
from shapely.affinity import rotate
from shapely.geometry import LineString, MultiLineString, Point
import shapely

from .agronomy import Agronomy, Intervention

TO_L93 = Transformer.from_crs("EPSG:4326", "EPSG:2154", always_xy=True)
TO_WGS = Transformer.from_crs("EPSG:2154", "EPSG:4326", always_xy=True)
STEP_S = 15            # une position toutes les 15 s
TRANSIT_KMH = 18.0
POWERED = {"tractor", "forager", "reaper"}

# Largeur de travail (m) et vitesse (km/h) par nature de matériel (variant Ekylibre).
WORK = {
    "plow": (1.8, 7.0), "superficial_plow": (4.0, 10.0), "sower": (4.0, 9.0), "all_inclusive_corn_sower": (4.5, 8.0),
    "sprayer": (24.0, 10.0), "spreader": (18.0, 12.0), "spreader_trailer": (8.0, 8.0), "hoe": (4.5, 8.0),
    "reaper": (6.0, 6.0), "forager": (4.5, 7.0), "mower": (3.0, 10.0), "hay_rake": (6.0, 12.0),
    "baler": (6.0, 8.0),
}


@dataclass
class Fix:
    at: datetime
    lon: float
    lat: float
    speed_kmh: float
    heading: float
    working: bool


def powered_unit(agro: Agronomy, i: Intervention) -> str | None:
    for p in i.params:
        if p.role == "tool" and agro.equipments[p.ref].nomen in POWERED:
            return p.ref
    return None


def _implement(agro: Agronomy, i: Intervention, unit: str) -> tuple[float, float]:
    nomens = [agro.equipments[p.ref].nomen for p in i.params if p.role == "tool" and p.ref != unit]
    for n in nomens + [agro.equipments[unit].nomen]:
        if n in WORK:
            return WORK[n]
    return (6.0, 8.0)


def _passes(field_l93, width: float) -> list[LineString]:
    """Passes parallèles au grand côté du rectangle englobant minimal, en boustrophédon."""
    rect = field_l93.minimum_rotated_rectangle
    xs, ys = rect.exterior.coords.xy
    edges = [((xs[k], ys[k]), (xs[k + 1], ys[k + 1])) for k in range(4)]
    (x0, y0), (x1, y1) = max(edges, key=lambda e: math.dist(*e))
    angle = math.degrees(math.atan2(y1 - y0, x1 - x0))
    c = field_l93.centroid
    flat = rotate(field_l93, -angle, origin=c)
    minx, miny, maxx, maxy = flat.bounds
    lines, y, k = [], miny + width / 2, 0
    while y < maxy:
        cut = flat.intersection(LineString([(minx - 1, y), (maxx + 1, y)]))
        parts = list(cut.geoms) if isinstance(cut, MultiLineString) else ([cut] if not cut.is_empty else [])
        for part in sorted(parts, key=lambda p: p.bounds[0], reverse=bool(k % 2)):
            if part.geom_type == "LineString" and part.length > 1:
                coords = list(part.coords)
                lines.append(LineString(coords[::-1] if k % 2 else coords))
        y += width
        k += 1
    return [rotate(line, angle, origin=c) for line in lines]


def _walk(path: LineString, start: datetime, kmh: float, working: bool) -> tuple[list[Fix], datetime]:
    speed = kmh / 3.6
    fixes, t, d = [], start, 0.0
    while d <= path.length:
        a = path.interpolate(d)
        b = path.interpolate(min(d + 1, path.length))
        heading = (math.degrees(math.atan2(b.x - a.x, b.y - a.y)) + 360) % 360
        lon, lat = TO_WGS.transform(a.x, a.y)
        fixes.append(Fix(t, round(lon, 7), round(lat, 7), kmh, round(heading, 1), working))
        d += speed * STEP_S
        t += timedelta(seconds=STEP_S)
    return fixes, t


def track(agro: Agronomy, i: Intervention, home) -> list[Fix]:
    """Trace d'un chantier : transit, passes sur chaque parcelle cible, retour ; bornée par la première période."""
    unit = powered_unit(agro, i)
    if unit is None:
        return []
    width, kmh = _implement(agro, i, unit)
    begin, end = i.periods[0]
    home_l93 = Point(TO_L93.transform(home.x, home.y))
    t, pos, fixes = begin, home_l93, []
    for code in i.targets():
        field_l93 = shapely.transform(agro.parcels[code].geom, TO_L93.transform, interleaved=False)
        passes = _passes(field_l93, width)
        if not passes:
            continue
        transit = LineString([pos.coords[0], passes[0].coords[0]])
        f, t = _walk(transit, t, TRANSIT_KMH, False)
        fixes += f
        for k, line in enumerate(passes):
            f, t = _walk(line, t, kmh, True)
            fixes += f
            if k + 1 < len(passes):
                f, t = _walk(LineString([line.coords[-1], passes[k + 1].coords[0]]), t, kmh / 2, False)
                fixes += f
            if t >= end:
                break
        pos = Point(passes[-1].coords[-1])
        if t >= end:
            break
    f, t = _walk(LineString([pos.coords[0], home_l93.coords[0]]), t, TRANSIT_KMH, False)
    fixes += f
    # Une position par horodatage (clé primaire binding_id, time) et rien après la fin de la période.
    seen, out = set(), []
    for x in fixes:
        if x.at not in seen and x.at <= end:
            seen.add(x.at)
            out.append(x)
    return out
