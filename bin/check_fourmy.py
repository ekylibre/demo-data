#!/usr/bin/env python3
"""Charge `fourmy/` dans une base Fourmy migrée, comme le fera le chargeur de démo (W2).

Usage : DATABASE_URL=postgres://fourmy:fourmy@127.0.0.1:55432/fourmy uv run bin/check_fourmy.py [dossier]

Reproduit `loadFixture` (packages/db/src/fixtures.ts : upsert par table avec
`json_populate_recordset`, valeurs par défaut des fixtures anciennes,
`fourmy_ensure_activities`), supprime d'abord la ferme (cascade), charge les
positions par COPY puis compare les comptes à `meta.expected.counts`. Le tout
dans une transaction : un échec ne laisse rien. Sans décalage de dates (le
décalage est du ressort du chargeur).
"""
from __future__ import annotations

import csv
import json
import os
import sys
from pathlib import Path

import psycopg

DEFAULTS = {  # comme loadFixture
    "interventions": {"staffing": "free", "affects_stock": True, "period_precision": "time"},
    "productions": {"declared": False, "cultivation_mode": "open_field"},
}


def main() -> int:
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "fourmy")
    fixture = json.loads((folder / "gaec-joulin.json").read_text(encoding="utf-8"))
    farm_id = fixture["meta"]["farmId"]
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM farms WHERE id = %s", (farm_id,))
        for table, rows in fixture["tables"].items():
            if not rows:
                continue
            rows = [{**DEFAULTS.get(table, {}), **r} for r in rows]
            cur.execute("""SELECT column_name FROM information_schema.columns
                           WHERE table_schema = 'public' AND table_name = %s AND column_name <> 'id'
                           ORDER BY ordinal_position""", (table,))
            cols = [c for (c,) in cur.fetchall()]
            unknown = sorted({k for r in rows for k in r} - set(cols) - {"id"})
            if unknown:
                raise SystemExit(f"{table} : colonnes absentes du schéma {unknown}")
            sets = ", ".join(f'"{c}" = EXCLUDED."{c}"' for c in cols)
            cur.execute(f"""INSERT INTO {table} SELECT * FROM json_populate_recordset(NULL::{table}, %s::json)
                            ON CONFLICT (id) DO UPDATE SET {sets}""", (json.dumps(rows),))
        cur.execute("SELECT fourmy_ensure_activities(%s)", (farm_id,))
        with open(folder / fixture["meta"]["positionsFile"], newline="", encoding="utf-8") as f, \
                cur.copy("COPY positions (farm_id, binding_id, time, point, speed, heading, attrs) FROM STDIN") as cp:
            for r in csv.DictReader(f):
                cp.write_row((farm_id, r["binding_id"], r["time"], f"SRID=4326;POINT({r['lon']} {r['lat']})",
                              r["speed"], r["heading"], json.dumps({"working": r["working"] == "true"})))
        bad = []
        for table, expected in fixture["meta"]["expected"]["counts"].items():
            key = "binding_id IN (SELECT id FROM tracker_bindings WHERE farm_id = %s)" if table == "positions" else None
            cur.execute(f"""SELECT count(*) FROM {table} t WHERE t.id = ANY(%s)""" if key is None else
                        f"SELECT count(*) FROM {table} WHERE {key}",
                        ([r["id"] for r in fixture["tables"][table]],) if key is None else (farm_id,))
            got = cur.fetchone()[0]
            print(f"{table:28} {got:7} / {expected}")
            if got != expected:
                bad.append(table)
        cur.execute("SELECT count(*) FROM activities WHERE farm_id = %s", (farm_id,))
        print(f"{'activities (déduites)':28} {cur.fetchone()[0]:7}")
        if bad:
            raise SystemExit(f"comptes différents : {bad}")
    print("Chargement Fourmy : OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
