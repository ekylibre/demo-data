"""Identité normalisée de la ferme (`ref/farm.yml`, D-1, J8, P-13).

Identité réelle du GAEC JOULIN conservée ; seuls l'IBAN et les mots de passe
sont neutralisés. Le nom est « GAEC JOULIN » partout (TELEPAC dit encore
« EARL JOULIN »).
"""
from __future__ import annotations

import yaml

from . import CAMPAIGNS, FARM_CODE, FARM_NAME, REFERENCE_YEAR
from .sources import Sources

# IBAN d'exemple de la Banque de France (clé valide, compte fictif) et BIC de la Banque de France.
DEMO_IBAN = "FR7630001007941234567890185"
DEMO_BIC = "BDFEFRPPCCT"
VISITOR_PASSWORD = "demo-gaec-joulin"  # public, affiché sur la page d'accueil des démos (au moins 10 caractères)

ACCOUNTS = [
    {"email": "demo@ekylibre.org", "name": "Visiteur de la démo", "role": "owner", "password": VISITOR_PASSWORD,
     "use": "visiteurs (Lyvre : utilisateur ; Fourmy : propriétaire)"},
    {"email": "ouvrier@ekylibre.org", "name": "Ouvrier de la démo", "role": "worker", "password": VISITOR_PASSWORD,
     "use": "vue terrain de Fourmy (F5)"},
    {"email": "duke@demo.ekylibre.org", "name": "Duke (assistant d'Aiffel)", "role": "service", "password": None,
     "use": "compte de service d'Aiffel, clé d'API lue dans Infisical (P-10)"},
]


# Position du siège (8 rue du Bouil Bleu, 17250 Saint-Porchaire), géocodée une fois le 04/12/2026 par la
# Base Adresse Nationale (api-adresse.data.gouv.fr) : résultat « housenumber », score 0,946. Fixée ici :
# les chargeurs ne géocodent pas.
HQ_INSEE = "17387"
HQ_LOCATION = {"lat": 45.827801, "lon": -0.783794, "source": "BAN, housenumber, score 0,946 (04/12/2026)"}


def fr_vat_number(siren: str) -> str:
    """N° de TVA intracommunautaire français, clé calculée depuis le SIREN : celui du manifeste d'alamano
    (FR17…) a une clé fausse, que les logiciels refusent."""
    return f"FR{(12 + 3 * (int(siren) % 97)) % 97:02d}{siren}"


def farm(src: Sources) -> str:
    company = src.manifest["company"]
    statement = src.telepac(REFERENCE_YEAR)
    mail = company["addresses"]["mail"]
    associates = [e for e in src.entities if e["linked_to"] == FARM_NAME and e["link"] == "management"]
    data = {
        "code": FARM_CODE,
        "name": FARM_NAME,
        "legal_form": "GAEC",
        "siret": str(company["siret"]),
        "siren": str(company["siret"])[:9],
        "vat_number": fr_vat_number(str(company["siret"])[:9]),
        "activity_code": company["activity_code"],
        "pacage": statement.pacage,
        "address": {"line": mail["line_4"].capitalize(), "postal_code": mail["line_6"].split()[0],
                    "city": " ".join(mail["line_6"].split()[1:]), "country": "FR", "insee_code": HQ_INSEE,
                    "location": HQ_LOCATION},
        "bank": {"iban": DEMO_IBAN, "bic": DEMO_BIC, "note": "IBAN fictif (exemple de la Banque de France)"},
        "associates": [{"first_name": a["first_name"], "last_name": a["last_name"]} for a in associates],
        "reference_year": REFERENCE_YEAR,
        "campaigns": list(CAMPAIGNS),
        "fiscal_year": {"start": "01-01", "end": "12-31"},
        "accounts": ACCOUNTS,
        "license": "CC-BY-SA-4.0",
        "attribution": "Jeu de démonstration GAEC JOULIN, Ekylibre (github.com/ekylibre/demo-data), CC-BY-SA 4.0",
    }
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=120)
