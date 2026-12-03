"""Pipeline (conception §3.2) : lecture, normalisation, enrichissement, émission, manifeste.

    uv run bin/build.py            # régénère ref/, lyvre/, fourmy/, aiffel/ et demo-data.yml
    uv run bin/build.py --check    # échoue si un fichier généré diffère (CI)
"""
from __future__ import annotations

import argparse
import csv
import difflib
import io
import json
import sys
from pathlib import Path

from . import dates, emit_aiffel, emit_fourmy, emit_lyvre, emit_ref, manifest
from .agronomy import build as build_agronomy
from .ids import Registry
from .sources import Sources

ROOT = Path(__file__).resolve().parent.parent


def to_json(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def to_csv(rows: list[dict], columns: list[str]) -> str:
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=columns, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: ("true" if v is True else "false" if v is False else v) for k, v in r.items()})
    return out.getvalue()


def generate(root: Path = ROOT) -> dict[str, str]:
    """Rend {chemin relatif : contenu} de tout ce que le pipeline écrit."""
    src = Sources(root / "demo")
    agro = build_agronomy(src, root / "sources")
    reg = Registry()
    files: dict[str, str] = {}

    fixture, positions = emit_fourmy.build(agro, src, reg)
    files["fourmy/gaec-joulin.json"] = to_json(fixture)
    files[f"fourmy/{emit_fourmy.POSITIONS_FILE}"] = to_csv(positions, emit_fourmy.POSITION_COLUMNS)
    mini, mini_positions = emit_fourmy.build(agro, src, Registry(), mini=True)
    files["fourmy/mini/gaec-joulin.json"] = to_json(mini)
    files["fourmy/mini/positions.csv"] = to_csv(mini_positions, emit_fourmy.POSITION_COLUMNS)

    for name, content in emit_lyvre.build(agro, src, reg).items():
        files[f"lyvre/{name}"] = content
    files["aiffel/farm.yml"] = emit_aiffel.build(agro, src, reg)

    files["ref/farm.yml"] = emit_ref.farm(src)
    files["ref/ids.csv"] = to_csv([dict(zip(("type", "code", "name", "uuid"), r)) for r in reg.rows()],
                                  ["type", "code", "name", "uuid"])
    files["ref/date-shift-cases.json"] = to_json(dates.cases())
    files["demo-data.yml"] = manifest.build(files, agro, fixture)
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description="Génère les sous-dossiers de la démo unifiée.")
    parser.add_argument("--check", action="store_true", help="ne rien écrire, échouer si un fichier diffère")
    args = parser.parse_args()
    files = generate()
    changed = []
    for rel, content in sorted(files.items()):
        path = ROOT / rel
        old = path.read_text(encoding="utf-8") if path.exists() else None
        if old == content:
            continue
        changed.append(rel)
        if args.check:
            diff = difflib.unified_diff((old or "").splitlines(), content.splitlines(), rel, rel, lineterm="", n=1)
            sys.stderr.write("\n".join(list(diff)[:40]) + "\n")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    for rel in changed:
        print(("différent : " if args.check else "écrit : ") + rel)
    if args.check and changed:
        print("Les fichiers générés ne sont pas à jour : lancer uv run bin/build.py", file=sys.stderr)
        return 1
    print(f"{len(files)} fichiers, {len(changed)} modifiés.")
    return 0
