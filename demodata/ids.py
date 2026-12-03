"""Référentiel commun (P-2) : un code stable par objet partagé, un UUID v5 dérivé du code."""
from __future__ import annotations

import re
import unicodedata
import uuid

# Espace de noms fixe du jeu de démo : ne jamais le changer, tous les identifiants en dépendent.
NAMESPACE = uuid.UUID("6f1d2c1e-8a4b-5d7e-9c3f-0a1b2c3d4e5f")


def uid(code: str) -> str:
    """UUID v5 du code dans l'espace de noms du jeu de démo."""
    return str(uuid.uuid5(NAMESPACE, code))


def slug(text: str) -> str:
    """Majuscules ASCII, chiffres et tirets : « Crédit qui bricole » → « CREDIT-QUI-BRICOLE »."""
    ascii_ = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]+", "-", ascii_.upper()).strip("-")


class Registry:
    """Table de correspondance publiée dans `ref/ids.csv` (type, code, nom, uuid)."""

    def __init__(self) -> None:
        self._rows: dict[str, tuple[str, str, str]] = {}

    def add(self, kind: str, code: str, name: str) -> str:
        if code in self._rows and self._rows[code][0] != kind:
            raise ValueError(f"code {code} déjà pris par un objet de type {self._rows[code][0]}")
        self._rows[code] = (kind, name, uid(code))
        return uid(code)

    def rows(self) -> list[tuple[str, str, str, str]]:
        return sorted((kind, code, name, u) for code, (kind, name, u) in self._rows.items())
