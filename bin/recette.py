#!/usr/bin/env python3
"""Recette des démos en ligne (lot W6.1) : US-1 à US-4 et US-7 vérifiées sur les données, avec les clés de Duke.

Ce que l'on interroge est ce que voit Duke (Aiffel) : outils d'agent de Lyvre (`/api/v1/agent/tools`, clé
`lyv_…`) et MCP de Fourmy (`/mcp`, clé `fmy_…`). Les valeurs attendues viennent des fichiers générés du dépôt
(`lyvre/`, `ref/`), décalées comme le font les chargeurs (`année du jour − 2026`, rien après aujourd'hui).
Aucun appel au modèle d'IA : la réponse de Duke elle-même se juge avec `python -m aiffel_demo golden`.

    LYVRE_DEMO_SERVICE_KEY=… FOURMY_DEMO_API_KEY=… python3 bin/recette.py [--today AAAA-MM-JJ] [--markdown FICHIER]

Adresses : `LYVRE_DEMO_URL`, `FOURMY_DEMO_URL`, `AIFFEL_DEMO_URL` (défaut `https://demo.<outil>.org`). Versions
chargées (US-4) : avec `LYVRE_DEMO_ADMIN_TOKEN` et `AIFFEL_DEMO_ADMIN_TOKEN`, sinon non vérifiées pour ces deux.
Compléments de Fourmy (retours de test du 04/12/2026, « RT ») : avec `FOURMY_DEMO_ADMIN_TOKEN`, lus dans l'état
du dernier chargement (`GET /api/v1/admin/demo/status` : comptes chargés, étapes d'après chargement) ; l'état est
en mémoire du serveur, vide après un redémarrage (contrôles alors « non vérifié »). Sols, IFT et TVA de Fourmy ne
sont exposés ni par le MCP ni par cet état : « non vérifié » tant que Fourmy ne les publie pas.
Code de sortie 1 si un contrôle échoue ; les écarts connus (`écart`) ne font pas échouer.
"""
from __future__ import annotations

import argparse
import calendar
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_YEAR = 2026
# Ventes de récolte (libellé Lyvre) et activité Fourmy correspondante (ref/ : mêmes articles).
CROPS = {"Blé tendre": "Blé tendre d'hiver", "Tournesol": "Tournesol", "Soja": "Soja"}


@dataclass
class Check:
    story: str
    label: str
    status: str          # ok, échec, écart, non vérifié
    detail: str = ""


class Clock:
    def __init__(self, today: date):
        self.today = today
        self.delta = today.year - REFERENCE_YEAR

    def day(self, value: str) -> date:
        d = date.fromisoformat(value[:10])
        year = d.year + self.delta
        return d.replace(year=year, day=min(d.day, calendar.monthrange(year, d.month)[1]))

    def past(self, value: str) -> bool:
        return self.day(value) <= self.today


def money(text: str | None) -> Decimal:
    """« 12 280,80 € » → Decimal."""
    if not text:
        return Decimal(0)
    clean = "".join(c for c in text if c.isdigit() or c in ",.-")
    return Decimal(clean.replace(",", "."))


def _post(url: str, body: dict, headers: dict, timeout: float = 60) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "Content-Type": "application/json", "User-Agent": "demo-data-recette", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _get(url: str, headers: dict, timeout: float = 30) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": "demo-data-recette", "Accept": "application/json",
                                               **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class Lyvre:
    def __init__(self, base: str, key: str):
        self.base, self.auth = base.rstrip("/"), {"Authorization": f"Bearer {key}"}

    def tool(self, name: str, **args) -> dict:
        code, raw = _post(f"{self.base}/api/v1/agent/tools/{name}", args, self.auth)
        body = json.loads(raw or b"{}")
        if code != 200:
            raise RuntimeError(f"Lyvre {name} : HTTP {code} {body.get('error', {}).get('message', '')}")
        return body.get("result", body)


class Fourmy:
    def __init__(self, base: str, key: str):
        self.base, self.headers = base.rstrip("/"), {"x-api-key": key,
                                                     "Accept": "application/json, text/event-stream"}

    def tool(self, name: str, **args) -> dict:
        code, raw = _post(f"{self.base}/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                               "params": {"name": name, "arguments": args}}, self.headers)
        if code != 200:
            raise RuntimeError(f"Fourmy {name} : HTTP {code}")
        text = raw.decode()
        payload = next((json.loads(l[5:] if l.startswith("data:") else l) for l in text.splitlines()
                        if l.strip().lstrip("data:").strip().startswith("{")), None)
        result = (payload or {}).get("result") or {}
        if result.get("isError"):
            raise RuntimeError(f"Fourmy {name} : {result['content'][0]['text'][:200]}")
        content = result.get("structuredContent")
        if content is None:
            blob = result["content"][0]["text"]
            content = json.loads(blob[blob.index("{"):])
        return content

    def all_interventions(self, **args) -> list[dict]:
        out, cursor = [], None
        while True:
            page = self.tool("interventions_periode", **args, **({"curseur": cursor} if cursor else {}))
            out += page["interventions"]
            cursor = page.get("curseur_suivant")
            if not cursor:
                return out


def _fr_date(value: str) -> date:
    return datetime.strptime(value[:10], "%d/%m/%Y").date()


def run(today: date, env: dict[str, str]) -> list[Check]:
    clock = Clock(today)
    n, prev = today.year, today.year - 1
    checks: list[Check] = []

    def check(story, label, fn):
        try:
            status, detail = fn()
        except Exception as exc:          # un contrôle qui plante est un échec, les autres continuent
            status, detail = "échec", f"{type(exc).__name__} : {exc}"
        checks.append(Check(story, label, status, detail))

    lyvre = Lyvre(env.get("LYVRE_DEMO_URL") or "https://demo.lyvre.org", env.get("LYVRE_DEMO_SERVICE_KEY", ""))
    fourmy = Fourmy(env.get("FOURMY_DEMO_URL") or "https://demo.fourmy.org", env.get("FOURMY_DEMO_API_KEY", ""))
    expected = json.loads((ROOT / "lyvre" / "expected.json").read_text("utf-8"))
    sales = json.loads((ROOT / "lyvre" / "n" / "sales.json").read_text("utf-8"))
    deliveries = json.loads((ROOT / "lyvre" / "n" / "deliveries.json").read_text("utf-8"))
    sales_prev = json.loads((ROOT / "lyvre" / "n1" / "sales.json").read_text("utf-8"))
    # Registre repris en N-1 (n1/), acquisitions de N (n/) : format lyvre-demo/2.
    assets = [a for folder in ("n1", "n") for a in json.loads((ROOT / "lyvre" / folder / "assets.json").read_text("utf-8"))]
    farm_name = (ROOT / "ref" / "farm.yml").read_text("utf-8").split("\nname: ", 1)[1].split("\n", 1)[0].strip()
    sales_past = [s for s in sales if s.get("document", "invoice") == "invoice" and clock.past(s["date"])]

    # --- US-1 : Lyvre -------------------------------------------------------------------------------------
    def fiscal_years():
        ctx = lyvre.tool("get_context")
        years = {fy["label"]: fy["status"] for fy in ctx["fiscal_years"]}
        want = {str(n - 2), str(prev), str(n)}
        if not want <= set(years):
            return "échec", f"exercices {sorted(years)} ; attendus {sorted(want)}"
        if years[str(n)] != "open" or years[str(prev)] == "open":
            return "échec", f"N-1 {years[str(prev)]}, N {years[str(n)]}"
        return "ok", f"{n - 2}, {prev} ({years[str(prev)]}), {n} ({years[str(n)]})"
    check("US-1", "Lyvre : exercices N-2 à N, N-1 arrêté, N ouvert", fiscal_years)

    def result_fec():
        got = money(lyvre.tool("get_balances", prefixes="6 7", fiscal_year=str(n - 2))["total_debit_minus_credit"])
        want = -Decimal(expected[f"fec/FEC{REFERENCE_YEAR - 2}1231.txt"]["result_cents"]) / 100
        return ("ok" if got == want else "échec"), f"résultat N-2 {-got} € (attendu {-want} €)"
    check("US-1", "Lyvre : résultat de N-2 = FEC du jeu", result_fec)

    def revenue_prev():
        got = money(lyvre.tool("get_balances", prefixes="701", fiscal_year=str(prev))["total_debit_minus_credit"])
        want = sum(Decimal(s["untaxed"]) for s in sales_prev if s.get("document", "invoice") == "invoice")
        return ("ok" if -got == want else "échec"), f"ventes 701 de N-1 : {-got} € HT (attendu {want} €)"
    check("US-1", "Lyvre : chiffre d'affaires de N-1 saisi = pièces du jeu (n1/)", revenue_prev)

    def sales_n():
        got = lyvre.tool("list_sales", date_from=f"{n}-01-01", date_to=f"{n}-12-31", limit=200)
        count = got["count"]
        milk = sum(1 for s in sales_past if s["lines"][0]["account"].startswith("7012"))
        crops = sum(1 for s in sales_past if s["lines"][0]["account"].startswith("7011"))
        ok = count == len(sales_past) and (milk > 0 or today.month == 1)
        return ("ok" if ok else "échec"), f"{count} factures (attendu {len(sales_past)} : {milk} de lait, {crops} de récolte)"
    check("US-1", "Lyvre : ventes de lait et de céréales de N", sales_n)

    def revenue_n():
        got = money(lyvre.tool("get_balances", prefixes="701", fiscal_year=str(n))["total_debit_minus_credit"])
        want = sum(Decimal(s["untaxed"]) for s in sales_past)
        return ("ok" if -got == want else "échec"), f"ventes 701 : {-got} € HT (attendu {want} €)"
    check("US-1", "Lyvre : chiffre d'affaires de N = pièces du jeu", revenue_n)

    def assets_n():
        got = lyvre.tool("list_assets")
        items = got.get("assets") or got.get("items") or []
        want = sum(1 for a in assets if clock.past(a["in_service"]))
        return ("ok" if len(items) == want else "échec"), f"{len(items)} immobilisations (attendu {want})"
    check("US-1", "Lyvre : immobilisations", assets_n)

    def aids_n():
        got = lyvre.tool("get_aids", campaign=str(n))
        items = got.get("aids") or got.get("items") or got.get("files") or []
        return ("ok" if len(items) == expected["n"]["aids"] else "échec"), f"{len(items)} dossiers PAC de {n}"
    check("US-1", "Lyvre : aides PAC de N", aids_n)

    # US-2 « mêmes activités qu'en analytique Lyvre » : retiré pour l'instant (décision du 03/12/2026, le jeu ne
    # charge pas d'analytique dans Lyvre).


    # --- US-2 : Fourmy ------------------------------------------------------------------------------------
    rotation: dict[str, list[str]] = {}

    def rotation_n():
        got = fourmy.tool("assolement", campagne=n)
        for act in got["activites"]:
            rotation[act["activite"]] = act["parcelles"]
        missing = [a for a in CROPS.values() if a not in rotation]
        status = "ok" if rotation and not missing else "échec"
        return status, f"{len(rotation)} activités sur {got.get('surface_totale_ha', '?')} ha" + \
            (f" ; absentes : {', '.join(missing)}" if missing else "")
    check("US-2", f"Fourmy : assolement de la campagne N ({n})", rotation_n)

    interventions: list[dict] = []

    def interventions_n():
        # Une campagne commence aux semis d'automne de l'année d'avant, et l'outil ne filtre pas par campagne :
        # on compare toute la fenêtre (août N-1 à décembre N) au jeu (table des interventions de Fourmy,
        # décalée). Le volume par campagne (J12 : 50 à 80) est celui du générateur (2026 : 54).
        interventions.extend(fourmy.all_interventions(du=f"{n}-01-01", au=f"{n}-12-31"))
        window = fourmy.all_interventions(du=f"{prev}-08-01", au=f"{prev}-12-31") + interventions  # 366 j au plus
        table = json.loads((ROOT / "fourmy" / "gaec-joulin.json").read_text("utf-8"))["tables"]["interventions"]
        start, end = date(prev, 8, 1), date(n, 12, 31)
        want = sum(1 for i in table if start <= clock.day(i["started_at"]) <= end and clock.past(i["started_at"]))
        done = [i for i in window if i.get("statut") == "réalisée"]
        ok = len(window) == want and all(_fr_date(i["debut"]) <= today for i in done)
        return ("ok" if ok else "échec"), (f"{len(window)} interventions d'août {prev} à décembre {n} (attendu {want}), "
                                           f"dont {len(interventions)} en {n}")
    check("US-2", "Fourmy : interventions de la campagne N = jeu", interventions_n)

    # --- US-3 : cohérence Lyvre × Fourmy -------------------------------------------------------------------
    for crop, activity in CROPS.items():
        def coherence(crop=crop, activity=activity):
            notes = sorted({clock.day(d["date"]) for d in deliveries
                            if d["lines"][0]["label"].startswith(crop) and clock.past(d["date"])})
            harvests = [i for i in interventions if i.get("type") == "Récolte" and i.get("statut") == "réalisée"
                        and set(i["parcelles"]) & set(rotation.get(activity, []))]
            ends = sorted({_fr_date(i["fin"]) for i in harvests})
            entries = lyvre.tool("search_entries", fiscal_year=str(n), account_prefix="7011", text=crop)["lines"]
            sold = sum(money(e["credit"]) - money(e["debit"]) for e in entries)
            want = sum(Decimal(s["untaxed"]) for s in sales_past if s["lines"][0]["label"].startswith(crop))
            parcels = sorted({p for i in harvests for p in i["parcelles"]})
            if not notes and not harvests:
                return "ok", "pas encore récolté"
            ok = notes == ends and sold == want and set(parcels) <= set(rotation.get(activity, []))
            return ("ok" if ok else "échec"), (
                f"bons Lyvre {', '.join(d.strftime('%d/%m') for d in notes)} ; récoltes Fourmy "
                f"{', '.join(d.strftime('%d/%m') for d in ends)} sur {len(parcels)} parcelles ; ventes {sold} € HT "
                f"(attendu {want} €)")
        check("US-3", f"{crop} : bons de livraison = récoltes, ventes = pièces", coherence)

    # --- US-4 : versions chargées ---------------------------------------------------------------------------
    def versions():
        seen, missing = {}, []
        code, raw = _get((env.get("FOURMY_DEMO_URL") or "https://demo.fourmy.org").rstrip("/") + "/api/v1/demo", {})
        seen["Fourmy"] = json.loads(raw).get("version") if code == 200 else f"HTTP {code}"
        for name, url_env, default, path, token_env, key in (
                ("Lyvre", "LYVRE_DEMO_URL", "https://demo.lyvre.org", "/api/v1/demo/status", "LYVRE_DEMO_ADMIN_TOKEN",
                 "loaded"),
                ("Aiffel", "AIFFEL_DEMO_URL", "https://demo.aiffel.org", "/demo/status", "AIFFEL_DEMO_ADMIN_TOKEN",
                 "result")):
            if not env.get(token_env):
                missing.append(name)
                continue
            code, raw = _get((env.get(url_env) or default).rstrip("/") + path,
                             {"Authorization": f"Bearer {env[token_env]}"})
            seen[name] = ((json.loads(raw).get(key) or {}).get("version")) if code == 200 else f"HTTP {code}"
        values = set(seen.values())
        detail = ", ".join(f"{k} {v}" for k, v in seen.items()) + (f" ; non lus : {', '.join(missing)}" if missing
                                                                   else "")
        if len(values) != 1 or None in values or any(str(v).startswith("HTTP") for v in values):
            return "échec", detail
        return ("ok" if not missing else "non vérifié"), detail
    check("US-4", "Même version du jeu dans les démos", versions)

    # --- US-7 : fenêtre glissante -----------------------------------------------------------------------------
    def window():
        ctx = lyvre.tool("get_context")
        name = (ctx.get("organization") or {}).get("name") or ctx.get("name") or farm_name
        open_years = [fy["label"] for fy in ctx["fiscal_years"] if fy["status"] == "open"]
        detail = f"exercice ouvert {', '.join(open_years)}, campagne Fourmy {n} ({'présente' if rotation else 'absente'})"
        if open_years != [str(n)] or not rotation:
            return "échec", detail
        return "ok", detail + (f" ; {name}" if name else "")
    check("US-7", f"La campagne N est l'année du jour ({n})", window)

    # --- RT : compléments de Fourmy (retours de test de demo.fourmy.org) ---------------------------------
    fixture = json.loads((ROOT / "fourmy" / "gaec-joulin.json").read_text("utf-8"))
    state: dict = {}

    def fourmy_state() -> dict:
        if not state and env.get("FOURMY_DEMO_ADMIN_TOKEN"):
            code, raw = _get((env.get("FOURMY_DEMO_URL") or "https://demo.fourmy.org").rstrip("/")
                             + "/api/v1/admin/demo/status", {"Authorization": f"Bearer {env['FOURMY_DEMO_ADMIN_TOKEN']}"})
            state.update(json.loads(raw) if code == 200 else {"state": f"HTTP {code}"})
        return state

    def loaded() -> tuple[str, str] | None:
        """None si l'état du dernier chargement est lisible, sinon le résultat « non vérifié » à rendre."""
        if not env.get("FOURMY_DEMO_ADMIN_TOKEN"):
            return "non vérifié", "FOURMY_DEMO_ADMIN_TOKEN absent"
        st = fourmy_state()
        if st.get("state") != "done" or not st.get("result"):
            return "non vérifié", f"état du dernier chargement : {st.get('state')} (vide après un redémarrage)"
        return None

    def photos():
        if (skip := loaded()) is not None:
            return skip
        got = (state["result"].get("counts") or {}).get("person_photos")
        want = fixture["meta"]["expected"]["counts"].get("person_photos", 0)
        return ("ok" if got == want else "échec"), f"{got} photos chargées (attendu {want})"
    check("RT", "Fourmy : photos de l'équipe", photos)

    def headquarters():
        if (skip := loaded()) is not None:
            return skip
        after = state.get("after") or {}
        # La tâche IGN part du siège : Fourmy la refuse tant que le siège n'est pas placé.
        if after.get("ignJob"):
            return "ok", f"siège placé, préchargement IGN lancé (tâche {after['ignJob'][:8]})"
        return "échec", "aucune tâche IGN après le chargement : siège non placé ? " + "; ".join(after.get("errors") or [])
    check("RT", "Fourmy : siège placé et préchargement IGN", headquarters)

    def copernicus():
        if (skip := loaded()) is not None:
            return skip
        after = state.get("after") or {}
        value = after.get("copernicus")
        if value is None:
            return "échec", "intégration non posée : FOURMY_DEMO_COPERNICUS_CLIENT_ID/SECRET absents de la stack"
        return ("ok" if value else "échec"), "intégration posée" if value else "; ".join(after.get("errors") or [])
    check("RT", "Fourmy : intégration Copernicus", copernicus)

    soils = fixture["meta"].get("upserts", {}).get("parcel_soils", {}).get("count")
    for label, why in ((f"Fourmy : types de sol ({soils} parcelles)", "fiches sol non exposées (MCP, état de démo)"),
                       ("Fourmy : IFT des traitements calculés", "IFT non exposé (MCP, état de démo)"),
                       ("Fourmy : TVA = ref/farm.yml et Lyvre", "TVA non exposée (MCP Fourmy ; Lyvre ne donne que le SIREN)")):
        check("RT", label, lambda why=why: ("non vérifié", why))
    return checks


def report(today: date, checks: list[Check]) -> str:
    marks = {"ok": "✅", "échec": "❌", "écart": "⚠️", "non vérifié": "➖"}
    lines = [f"### Recette des démos GAEC JOULIN au {today.strftime('%d/%m/%Y')}", "",
             "| US | Contrôle | Résultat | Détail |", "| --- | --- | --- | --- |"]
    lines += [f"| {c.story} | {c.label} | {marks[c.status]} {c.status} | {c.detail} |" for c in checks]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--today", type=date.fromisoformat, default=datetime.now(ZoneInfo("Europe/Paris")).date(),
                        help="jour simulé par les chargeurs (défaut : aujourd'hui, heure de Paris)")
    parser.add_argument("--markdown", type=Path, help="écrire aussi le rapport dans ce fichier")
    args = parser.parse_args(argv)
    env = dict(os.environ)
    for name in ("LYVRE_DEMO_SERVICE_KEY", "FOURMY_DEMO_API_KEY"):
        if not env.get(name):
            parser.error(f"{name} est nécessaire")
    checks = run(args.today, env)
    text = report(args.today, checks)
    print(text)
    if args.markdown:
        args.markdown.write_text(text, encoding="utf-8")
    if path := env.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)
    return 1 if any(c.status == "échec" for c in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
