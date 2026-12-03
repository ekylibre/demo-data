"""Manifeste `demo-data.yml` (conception §3.3) : version, campagnes, formats, sommes SHA-256, comptes."""
from __future__ import annotations

import hashlib
from pathlib import Path

import yaml

from . import CAMPAIGNS, FARM_CODE, FARM_NAME, REFERENCE_YEAR, emit_aiffel, emit_fourmy, emit_lyvre

VERSION_FILE = Path(__file__).resolve().parent.parent / "VERSION"


def build(files: dict[str, str], agro, fixture) -> str:
    def part(prefix: str, fmt: str) -> dict:
        sums = {rel[len(prefix):]: hashlib.sha256(content.encode("utf-8")).hexdigest()
                for rel, content in sorted(files.items()) if rel.startswith(prefix)}
        return {"path": prefix, "format": fmt, "sha256": sums}

    counts = fixture["meta"]["expected"]["counts"]
    data = {
        "version": VERSION_FILE.read_text(encoding="utf-8").strip(),
        "reference_year": REFERENCE_YEAR,
        "campaigns": list(CAMPAIGNS),
        "farm": {"code": FARM_CODE, "name": FARM_NAME},
        "license": "CC-BY-SA-4.0",
        "date_shift": "delta = année civile du jour (Europe/Paris) - reference_year ; ref/date-shift-cases.json",
        "contents": {
            "ref": part("ref/", "demo-ref/1"),
            "lyvre": part("lyvre/", emit_lyvre.FORMAT),
            "fourmy": part("fourmy/", emit_fourmy.FORMAT),
            "aiffel": part("aiffel/", emit_aiffel.FORMAT),
        },
        "expected": {
            "parcels": len(agro.parcels),
            "hectares": round(sum(p.area_ha for p in agro.parcels.values()), 2),
            "interventions": counts["interventions"],
            "positions": counts["positions"],
        },
    }
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=120)
