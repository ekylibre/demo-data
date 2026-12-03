"""Émetteur Lyvre (format `lyvre-demo/1`, conception §6.1).

- `profile.json` : forme, régimes, associés, exercices (même forme que `tests/fixtures/agri` de Lyvre) ;
- `fec/FEC<année>.txt` : exercices N-2 et N-1, depuis l'export Istea (plan PCGA 1986 à 8 chiffres, que
  l'import FEC de Lyvre rapproche du plan agricole). N-2 garde ses à-nouveaux (import « history ») ; N-1
  les perd, Lyvre les génère à la clôture de N-2 ;
- `n/*.json` : pièces de l'exercice N (année de référence), saisies par le chargeur de démo comme un
  utilisateur : tiers, ventes, achats, immobilisations, aides, stocks d'ouverture, écritures diverses, et
  module Livraisons : catalogue des produits vendus (`products.json`) et bons de livraison des récoltes
  (`deliveries.json`, un bon par jour de récolte, sans prix, facturés ensemble par la vente qu'ils citent) ;
- `expected.json` : agrégats de contrôle des FEC (même forme que les fixtures agri) et comptes des pièces.

Toutes les dates sont celles de l'année de référence ; le chargeur les décale et écarte les pièces futures.
"""
from __future__ import annotations

import calendar
import json
import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import yaml

from . import CAMPAIGNS, FARM_NAME, REFERENCE_YEAR
from .agronomy import Agronomy
from .ids import Registry, slug, uid
from .sources import IsteaLine, Sources, dec, fr_date, iso_date

# Libellés et numéros visibles sans année : les dates sont décalées au chargement (année du jour − 2026),
# pas le texte ; « Lait de vache 01/2026 » sur une facture de 2027 serait faux. bin/validate.py le vérifie.
MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
          "novembre", "décembre")
_YEAR = re.compile(r"(?<!\d)20\d{2}(?!\d)")


def no_year(text: str) -> str:
    """« 2026INT » → « INT », « 2026-0312-BIN » → « 0312-BIN », « FERMAGE-2026 » → « FERMAGE »."""
    return re.sub(r"-{2,}", "-", _YEAR.sub("", text)).strip("- ")

FORMAT = "lyvre-demo/1"
FEC_YEARS = (REFERENCE_YEAR - 2, REFERENCE_YEAR - 1)
FEC_COLUMNS = ["JournalCode", "JournalLib", "EcritureNum", "EcritureDate", "CompteNum", "CompteLib", "CompAuxNum",
               "CompAuxLib", "PieceRef", "PieceDate", "EcritureLib", "Debit", "Credit", "EcritureLet", "DateLet",
               "ValidDate", "Montantdevise", "Idevise"]
# Journal Istea unique (STD) réparti d'après le code de pièce.
JOURNALS = [(r"^BO$", "AN", "À-nouveaux"), (r"^B\d", "BQ", "Banque CRCA"), (r"^C\d", "KA", "Coopérative Charentes"),
            (r"^M\d", "KB", "Coopérative Synteane"), (r"^V\d", "VE", "Ventes"), (r"^A\d", "AC", "Achats")]
OTHER_JOURNAL = ("OD", "Opérations diverses")
MISSING_LABELS = {"64600000": "COTISATIONS SOCIALES EXPLOITANT"}
UNITS = {"kilogram": "kg", "quintal": "q", "ton": "t", "liter": "L"}
CENT = Decimal("0.01")
SOURCES_DIR = Path(__file__).resolve().parent.parent / "sources"


def money(x) -> Decimal:
    return Decimal(str(x)).quantize(CENT, rounding=ROUND_HALF_UP)


def fr(x: Decimal) -> str:
    return f"{x:.2f}".replace(".", ",")


def cents(x: Decimal) -> int:
    return int((x * 100).to_integral_value())


def vat(untaxed: Decimal, rate: str) -> Decimal:
    return money(untaxed * Decimal(rate) / 100)


def month_day(y: int, m: int, day: int) -> date:
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))


# -- FEC ----------------------------------------------------------------------------------------------------
def _journal(entry: str) -> tuple[str, str]:
    for pattern, code, label in JOURNALS:
        if re.match(pattern, entry):
            return code, label
    return OTHER_JOURNAL


def fec(lines: list[IsteaLine], labels: dict[str, str], keep_opening: bool) -> tuple[str, dict]:
    """FEC d'un exercice : écritures regroupées par (date, pièce), numérotées par journal ; agrégats de contrôle."""
    groups: dict[tuple, list[IsteaLine]] = {}
    for line in lines:
        if line.entry == "BO" and not keep_opening:
            continue
        groups.setdefault((line.on, line.entry), []).append(line)
    numbers: dict[str, int] = defaultdict(int)
    rows, debit, credit, by_class = [], Decimal(0), Decimal(0), defaultdict(Decimal)
    for (on, entry), group in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        code, label = _journal(entry)
        numbers[code] += 1
        num = f"{code}{numbers[code]:06d}"
        day = on.strftime("%Y%m%d")
        for line in group:
            rows.append([code, label, num, day, line.account, labels.get(line.account) or MISSING_LABELS[line.account],
                         "", "", entry, day, line.label, fr(line.debit), fr(line.credit), "", "", day, "", "EUR"])
            debit += line.debit
            credit += line.credit
            by_class[line.account[0]] += line.debit - line.credit
    if debit != credit:
        raise ValueError(f"FEC déséquilibré : {debit} ≠ {credit}")
    text = "\n".join("\t".join(r) for r in [FEC_COLUMNS] + rows) + "\n"
    expected = {"lines": len(rows), "entries": sum(numbers.values()),
                "total_debit_cents": cents(debit), "total_credit_cents": cents(credit),
                "class_net_debit_cents": {k: cents(v) for k, v in sorted(by_class.items())},
                "result_cents": -cents(by_class["6"] + by_class["7"])}
    return text, expected


# -- Pièces de l'exercice N ---------------------------------------------------------------------------------
def _line(label, quantity, unit, unit_price, vat_rate, account, **extra) -> dict:
    return {"label": label, "quantity": float(quantity), "unit": unit, "unit_price": f"{money(unit_price)}",
            "vat_rate": vat_rate, "account": account, **extra}


def _piece(kind, ref, on: date, entity, lines, payment_days=None, **extra) -> dict:
    untaxed = sum(money(Decimal(str(l["quantity"])) * Decimal(l["unit_price"])) for l in lines)
    tax = sum(vat(money(Decimal(str(l["quantity"])) * Decimal(l["unit_price"])), l["vat_rate"]) for l in lines)
    piece = {"id": uid(f"{kind}-{ref}"), "ref": ref, "date": on.isoformat(), "entity": entity, "lines": lines,
             "untaxed": f"{untaxed}", "tax": f"{tax}", "total": f"{untaxed + tax}", **extra}
    if payment_days is not None:
        piece["payment"] = {"date": (on + timedelta(days=payment_days)).isoformat(), "amount": f"{untaxed + tax}"}
    return piece


def _complete_monthly(rows: list[dict], year: int) -> list[dict]:
    """Complète jusqu'en décembre une série mensuelle sur le modèle de son dernier mois."""
    rows = sorted(rows, key=lambda r: r["date"])
    if not rows:
        return rows
    last = rows[-1]
    for m in range(last["date"].month + 1, 13):
        rows.append({**last, "date": month_day(year, m, last["date"].day), "ref": f"{year}{m:02d}"})
    return rows


def sales(agro: Agronomy, src: Sources, cfg: dict) -> list[dict]:
    milk = cfg["milk"]
    rows = []
    for r in src.csv("sales.csv"):
        on = iso_date(r["Date"])
        if on.year == REFERENCE_YEAR:
            rows.append({"date": on, "ref": r["Reference"], "variant": r["variant_nomen"], "quantity": dec(r["quantité"]),
                         "price": dec(r["Prix unitaire HT"]), "vat": r["Taux TVA"].replace(",", ".")})
    out = []
    for r in _complete_monthly(rows, REFERENCE_YEAR):
        out.append(_piece("VENTE", f"LAIT-{r['ref']}", r["date"], milk["entity"],
                          [_line(f"Lait de vache, {MONTHS[r['date'].month - 1]}", r["quantity"], "L",
                                 r["price"], r["vat"], milk["account"])],
                          payment_days=milk["payment_days"], document="invoice"))
    grain = cfg["grain_sales"]
    ends: dict[str, date] = {}
    for i in agro.interventions:
        for article in i.harvest:
            if i.campaign == REFERENCE_YEAR:
                ends[article] = max(ends.get(article, date.min), i.periods[-1][1].date())
    days = harvest_days(agro)
    for (campaign, code), qty in sorted(agro.harvest_totals().items()):
        a = agro.articles[code]
        if campaign != REFERENCE_YEAR or not a.sale_price or not a.sold:
            continue
        on = ends[code] + timedelta(days=grain["invoice_after_days"])
        sold = round(qty * a.sold, 1)
        ref = f"{slug(a.name)}-{campaign}"
        out.append(_piece("VENTE", ref, on, a.buyer,
                          [_line(f"{a.name}, récolte", sold, UNITS.get(a.unit, a.unit), a.sale_price,
                                 grain["vat_rate"], grain["account"], article=f"ART-{code}")],
                          payment_days=grain["payment_days"], document="invoice",
                          deliveries=[uid(f"BL-{ref}-{d.isoformat()}") for d in sorted(days[code])]))
    return sorted(out, key=lambda p: (p["date"], p["ref"]))


def purchases(agro: Agronomy, src: Sources, cfg: dict) -> list[dict]:
    accounts = cfg["purchases_accounts"]
    out = []
    for r in src.csv("purchases.csv"):
        on = iso_date(r["Date"])
        if on.year != REFERENCE_YEAR:
            continue
        variant = r["Variante Code/Nomen"]
        out.append(_piece("ACHAT", f"{slug(r['Fournisseur'])}-{r['N°Facture']}", on, r["Fournisseur"],
                          [_line(variant.replace("_", " ").capitalize(), dec(r["quantité"]), None,
                                 dec(r["Prix unitaire HT"]), r["Taux TVA"].replace(",", "."), accounts[variant])],
                          payment_days=30, invoice_number=no_year(r["N°Facture"])))
    # Intrants : mêmes livraisons que les mouvements de stock « purchase » de Fourmy (10 jours avant le
    # premier usage du mois), une facture par fournisseur et par mois de livraison.
    cfg_in = cfg["input_purchases"]
    need: dict[tuple[str, int, int], tuple[float, object]] = {}
    for i in agro.interventions:
        area_ha = sum(agro.parcels[c].area_ha for c in i.targets())
        for p in i.params:
            a = agro.articles[p.ref] if p.role == "input" else None
            if a is None or a.price is None:
                continue
            key = (p.ref, i.started_at.year, i.started_at.month)
            qty, first = need.get(key, (0.0, i.started_at))
            need[key] = (qty + p.quantity * area_ha, min(first, i.started_at))
    invoices: dict[tuple[str, int, int], list] = defaultdict(list)
    for (code, y, m), (qty, first) in sorted(need.items()):
        delivered = (first - timedelta(days=10)).date()
        if delivered.year == REFERENCE_YEAR:
            a = agro.articles[code]
            invoices[(a.supplier, delivered.year, delivered.month)].append((delivered, a, round(qty, 1)))
    for (supplier, y, m), items in sorted(invoices.items()):
        on = min(d for d, _, _ in items)
        lines = [_line(a.name, qty, UNITS.get(a.unit, a.unit), a.price, cfg_in["vat_rate"],
                       cfg_in["accounts"][a.kind], article=f"ART-{a.code}") for _, a, qty in items]
        out.append(_piece("ACHAT", f"{slug(supplier)}-INTRANTS-{y}{m:02d}", on, supplier, lines,
                          payment_days=cfg_in["payment_days"], invoice_number=f"APPRO-{m:02d}"))
    for r in cfg["rents"] + cfg["investment"]:
        on = iso_date(r["date"])
        out.append(_piece("ACHAT", f"{slug(r['entity'])}-{r['invoice']}", on, r["entity"],
                          [_line(r["label"], 1, None, r["untaxed"], r["vat_rate"], r["account"])],
                          payment_days=r.get("payment_days", 30), invoice_number=no_year(r["invoice"])))
    return sorted(out, key=lambda p: (p["date"], p["ref"]))


def assets(agro: Agronomy, src: Sources, cfg: dict) -> list[dict]:
    """Immobilisations : celles d'alamano avec les amortissements antérieurs au 1er janvier N, plus celles de N."""
    opening = date(REFERENCE_YEAR, 1, 1)
    out = []
    for r in src.csv("fixed_assets.csv", sep=";"):
        values = list(r.values())
        code, label, amount = values[1], values[2], money(dec(values[4]))
        in_service, rate = fr_date(values[7]), dec(values[9])
        years = int(100 / rate)
        elapsed = Decimal((opening - in_service).days) / Decimal("365")
        prior = min(amount, money(amount * rate / 100 * elapsed))
        out.append({"id": uid(f"IMMO-{code}"), "code": code, "label": label, "account": "2154",
                    "amount": f"{amount}", "in_service": in_service.isoformat(), "method": "linear",
                    "duration_years": years, "prior_depreciation": f"{prior}",
                    "equipment": uid(f"MAT-{code}") if code in agro.equipments else None})
    for r in cfg["investment"]:
        code = slug(r["label"])
        out.append({"id": uid(f"IMMO-{code}"), "code": code, "label": r["label"], "account": r["account"],
                    "amount": f"{money(r['untaxed'])}", "in_service": r["in_service"], "method": "linear",
                    "duration_years": r["duration_years"], "prior_depreciation": "0.00", "equipment": None,
                    "purchase": uid(f"ACHAT-{slug(r['entity'])}-{r['invoice']}")})
    return out


def harvest_days(agro: Agronomy) -> dict[str, dict[date, float]]:
    """Quantités récoltées de la campagne N par article et par jour (fin du chantier)."""
    out: dict[str, dict[date, float]] = defaultdict(lambda: defaultdict(float))
    for i in agro.interventions:
        if i.campaign == REFERENCE_YEAR:
            for article, qty in i.harvest.items():
                out[article][i.periods[-1][1].date()] += qty
    return out


def products(agro: Agronomy, cfg: dict, sales_: list[dict]) -> list[dict]:
    """Catalogue des produits vendus sur bon de livraison : prix, TVA et compte de la vente."""
    grain = cfg["grain_sales"]
    codes = sorted({l["article"] for s in sales_ if s.get("deliveries") for l in s["lines"]})
    out = []
    for ref in codes:
        a = agro.articles[ref.removeprefix("ART-")]
        out.append({"id": uid(f"PRODUIT-{ref}"), "article": ref, "name": a.name, "unit": UNITS.get(a.unit, a.unit),
                    "unit_price": f"{money(a.sale_price)}", "vat_rate": grain["vat_rate"], "account": grain["account"]})
    return out


def deliveries(agro: Agronomy, sales_: list[dict]) -> list[dict]:
    """Bons de livraison des récoltes vendues : un par jour de récolte, quantité au prorata de la part vendue
    (le dernier bon porte l'arrondi, la somme des bons = quantité facturée), sans prix."""
    days = harvest_days(agro)
    out = []
    for sale in sales_:
        if not sale.get("deliveries"):
            continue
        (line,) = sale["lines"]
        code = line["article"].removeprefix("ART-")
        harvested = days[code]
        total = sum(harvested.values())
        sold = Decimal(str(line["quantity"]))
        rest = sold
        ordered = sorted(harvested)
        for k, day in enumerate(ordered):
            qty = rest if k == len(ordered) - 1 else Decimal(str(round(harvested[day] / total * float(sold), 1)))
            rest -= qty
            out.append({"id": uid(f"BL-{sale['ref']}-{day.isoformat()}"), "date": day.isoformat(),
                        "entity": sale["entity"], "sale": sale["id"],
                        "lines": [{"article": line["article"], "label": line["label"], "quantity": float(qty),
                                   "unit": line["unit"]}]})
        if rest != 0 or any(Decimal(str(n["lines"][0]["quantity"])) <= 0 for n in out if n["sale"] == sale["id"]):
            raise ValueError(f"bons de {sale['ref']} : quantités incohérentes")
    return sorted(out, key=lambda n: (n["date"], n["id"]))


def aids(cfg: dict) -> list[dict]:
    a = cfg["aids"]
    return [{"id": uid(f"AIDE-{slug(item['label'])}-{REFERENCE_YEAR}"), "entity": a["entity"],
             "program": a["campaign_label"], "scheme": item["scheme"], "campaign": REFERENCE_YEAR,
             "label": item["label"],
             "amount": f"{money(item['amount'])}", "account": item["account"], "paid_on": item["paid_on"]}
            for item in a["items"]]


def stock(agro: Agronomy, cfg: dict) -> list[dict]:
    """Stocks au 1er janvier N : cheptel laitier, récoltes de N-1 non vendues."""
    at = date(REFERENCE_YEAR, 1, 1).isoformat()
    out = [{"id": uid(f"STOCK-{slug(h['label'])}-{REFERENCE_YEAR}"), "date": at, "label": h["label"],
            "quantity": h["quantity"], "unit": h["unit"], "unit_value": f"{money(h['unit_value'])}",
            "account": h["account"]} for h in cfg["herd"]]
    for (campaign, code), qty in sorted(agro.harvest_totals().items()):
        a = agro.articles[code]
        if campaign == REFERENCE_YEAR - 1 and a.sale_price and a.sold and a.sold < 1:
            out.append({"id": uid(f"STOCK-{code}-{REFERENCE_YEAR}"), "date": at, "label": f"{a.name}, récolte précédente",
                        "quantity": round(qty * (1 - a.sold), 1), "unit": UNITS.get(a.unit, a.unit),
                        "unit_value": f"{money(a.sale_price)}", "account": "3551", "article": f"ART-{code}"})
    return out


def entries(src: Sources, cfg: dict) -> list[dict]:
    """Écritures sans pièce commerciale : salaires (bulletins d'alamano, complétés jusqu'en décembre), MSA."""
    rows = []
    for r in src.csv("payslips.csv"):
        on = iso_date(r["Date fin"])
        if on.year == REFERENCE_YEAR:
            rows.append({"date": on, "ref": r["Reference"], "who": r["Employé"], "net": money(dec(r["Montant"]))})
    out = []
    for r in _complete_monthly(rows, REFERENCE_YEAR):
        label = f"Salaire {r['who']}, {MONTHS[r['date'].month - 1]}"
        net = f"{r['net']}"
        out.append({"id": uid(f"OD-SALAIRE-{r['date'].isoformat()}"), "journal": "OD", "date": r["date"].isoformat(),
                    "label": label, "lines": [{"account": "64111", "debit": net, "credit": "0.00"},
                                              {"account": "421", "debit": "0.00", "credit": net}]})
        out.append({"id": uid(f"BQ-SALAIRE-{r['date'].isoformat()}"), "journal": "BQ", "date": r["date"].isoformat(),
                    "label": f"Virement {label.lower()}", "lines": [{"account": "421", "debit": net, "credit": "0.00"},
                                                                      {"account": "512", "debit": "0.00", "credit": net}]})
    for q in cfg["msa"]["quarters"]:
        amount = f"{money(q['amount'])}"
        out.append({"id": uid(f"BQ-MSA-{q['date']}"), "journal": "BQ", "date": q["date"],
                    "label": f"{cfg['msa']['entity']} cotisations des associés exploitants",
                    "lines": [{"account": "646", "debit": amount, "credit": "0.00"},
                              {"account": "512", "debit": "0.00", "credit": amount}]})
    return sorted(out, key=lambda e: (e["date"], e["journal"], e["id"]))


def entities(src: Sources, names: set[str]) -> list[dict]:
    out = []
    for e in src.entities:
        if e["name"] in names or e["client"] or e["supplier"]:
            out.append({"id": uid(f"TIERS-{slug(e['name'])}"), "name": e["name"], "kind": e["kind"],
                        "client": e["client"] or None, "supplier": e["supplier"] or None, "address": e["address"],
                        "postal_code": e["postal_code"], "city": e["city"], "siren": e["siren"], "vat": e["vat"]})
    known = {e["name"] for e in out}
    missing = sorted(names - known)
    if missing:
        raise ValueError(f"tiers absents d'alamano/entities.csv : {missing}")
    return out


def organization(src: Sources) -> dict:
    """Identité de la structure (mentions des factures), celle de `ref/farm.yml` ; IBAN fictif (P-13)."""
    from . import emit_ref

    ref = yaml.safe_load(emit_ref.farm(src))
    a = ref["address"]
    return {"name": ref["name"], "legal_form": "Groupement agricole d'exploitation en commun (GAEC)",
            "siren": ref["siren"], "vat_number": ref["vat_number"], "naf_code": ref["activity_code"].replace(".", ""),
            "address_line1": a["line"], "postal_code": a["postal_code"], "city": a["city"], "country": "France",
            "signatory_name": " ".join(f"{x['first_name']} {x['last_name']}" for x in ref["associates"][:1]),
            "signatory_title": "Associé gérant", "iban": ref["bank"]["iban"]}


def profile(src: Sources) -> dict:
    associates = [w for w in src.workers if w["kind"] in ("associate", "manager")]
    return {
        "label": FARM_NAME, "legal_form_code": "GAEC", "income_tax": "IR", "ba_regime": "simplified",
        "vat_regime": "rsa_installments", "chart": "agri", "slug": "gaec-joulin",
        "description": "Polyculture-élevage laitier en Charente-Maritime (démo unifiée Lyvre, Fourmy, Aiffel)",
        "associates": max(len(associates), 2),
        "fiscal_years": [{"file": f"fec/FEC{y}1231.txt", "start": f"{y}-01-01", "end": f"{y}-12-31",
                          "first_entry": f"{y}-01-01"} for y in FEC_YEARS],
        "current_year": {"start": f"{REFERENCE_YEAR}-01-01", "end": f"{REFERENCE_YEAR}-12-31"},
        "campaigns": list(CAMPAIGNS),
        "organization": organization(src),
    }


def build(agro: Agronomy, src: Sources, reg: Registry) -> dict[str, str]:
    cfg = yaml.safe_load((SOURCES_DIR / "complements.yml").read_text(encoding="utf-8"))
    files: dict[str, str] = {}
    expected: dict = {"format": FORMAT}
    lines = src.istea()
    labels = src.istea_labels
    for k, y in enumerate(FEC_YEARS):
        text, exp = fec([l for l in lines if l.on.year == y], labels, keep_opening=(k == 0))
        name = f"fec/FEC{y}1231.txt"
        files[name] = text
        expected[name] = exp

    n = {"sales": sales(agro, src, cfg), "purchases": purchases(agro, src, cfg), "assets": assets(agro, src, cfg),
         "aids": aids(cfg), "stock": stock(agro, cfg), "entries": entries(src, cfg)}
    n["products"] = products(agro, cfg, n["sales"])
    n["deliveries"] = deliveries(agro, n["sales"])
    names = {p["entity"] for kind in ("sales", "purchases", "aids") for p in n[kind]} | {cfg["msa"]["entity"]}
    n["entities"] = entities(src, names)
    for kind, rows in n.items():
        files[f"n/{kind}.json"] = json.dumps(rows, ensure_ascii=False, indent=1) + "\n"
    expected["n"] = {kind: len(rows) for kind, rows in sorted(n.items())}
    expected["n_totals"] = {
        "sales_untaxed": f"{sum(Decimal(p['untaxed']) for p in n['sales'])}",
        "purchases_untaxed": f"{sum(Decimal(p['untaxed']) for p in n['purchases'])}",
        "aids": f"{sum(Decimal(a['amount']) for a in n['aids'])}",
    }
    files["profile.json"] = json.dumps(profile(src), ensure_ascii=False, indent=1) + "\n"
    files["expected.json"] = json.dumps(expected, ensure_ascii=False, indent=1) + "\n"
    for row in n["entities"]:
        reg.add("tiers", f"TIERS-{slug(row['name'])}", row["name"])
    return files
