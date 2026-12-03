"""Décalage des dates au chargement (D-15, P-3, P-4).

Le dépôt est daté comme si la campagne en cours était `REFERENCE_YEAR`. Au
chargement, chaque outil ajoute `delta = année(aujourd'hui, Europe/Paris) −
REFERENCE_YEAR` années à toutes les dates ; le 29 février devient le 28 quand
l'année d'arrivée n'est pas bissextile. Ce qui tombe après l'instant du
chargement est écarté (Lyvre, Aiffel) ou devient prévu (Fourmy).

Ce module est la référence : les trois outils implémentent la même règle et la
testent avec `ref/date-shift-cases.json`, produit ici.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime

from . import REFERENCE_YEAR


def delta_for(today: date) -> int:
    return today.year - REFERENCE_YEAR


def shift_date(d: date, delta: int) -> date:
    year = d.year + delta
    day = d.day
    if d.month == 2 and d.day == 29 and not calendar.isleap(year):
        day = 28
    return d.replace(year=year, day=day)


def shift_datetime(dt: datetime, delta: int) -> datetime:
    shifted = shift_date(dt.date(), delta)
    return dt.replace(year=shifted.year, month=shifted.month, day=shifted.day)


def is_future(d: date | datetime, now: datetime) -> bool:
    """Après décalage : strictement après l'instant du chargement (comparaison à la date pour une date)."""
    if isinstance(d, datetime):
        return d > now
    return d > now.date()


def cases() -> list[dict]:
    """Cas de test communs aux trois chargeurs."""
    def case(name, today, source, expected, future=None):
        c = {"name": name, "today": today, "source": source, "delta": int(today[:4]) - REFERENCE_YEAR,
             "expected": expected}
        if future is not None:
            c["future"] = future
        return c

    return [
        case("année de référence : rien ne bouge", "2026-12-02", "2026-07-15", "2026-07-15", False),
        case("un an plus tard", "2027-03-15", "2026-07-15", "2027-07-15", True),
        case("passé lointain décalé", "2027-03-15", "2024-01-31", "2025-01-31", False),
        case("année antérieure (rechargement d'une démo figée)", "2025-06-01", "2026-03-01", "2025-03-01", False),
        case("29 février vers une année non bissextile", "2025-06-01", "2024-02-29", "2023-02-28", False),
        case("29 février vers une année bissextile", "2030-06-01", "2024-02-29", "2028-02-29", False),
        case("veille du jour du chargement", "2027-03-15", "2026-03-14", "2027-03-14", False),
        case("jour du chargement : pas dans le futur", "2027-03-15", "2026-03-15", "2027-03-15", False),
        case("lendemain du chargement", "2027-03-15", "2026-03-16", "2027-03-16", True),
        case("passage d'année", "2027-01-02", "2025-12-31", "2026-12-31", False),
        case("horodatage, heure conservée", "2027-03-15", "2026-03-10T08:30:00+01:00", "2027-03-10T08:30:00+01:00",
             False),
    ]
