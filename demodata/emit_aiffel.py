"""Émetteur Aiffel (format `aiffel-demo/1`, conception §8.1).

Aiffel ne garde pas de données agronomiques : seulement la ferme, l'agent,
les connexions (sans secrets : noms des variables d'environnement) et les
alias de mémoire qui relient le langage du visiteur aux codes du référentiel.
"""
from __future__ import annotations

import yaml

from . import CAMPAIGNS, FARM_CODE, FARM_NAME
from .agronomy import Agronomy
from .ids import Registry, uid
from .sources import Sources

FORMAT = "aiffel-demo/1"


def build(agro: Agronomy, src: Sources, reg: Registry) -> str:
    last = CAMPAIGNS[-1]
    memory = []
    for p in agro.parcels.values():
        memory.append({"kind": "alias", "text": p.name, "ref": f"PARC-{p.code}", "uuid": uid(f"PARC-{p.code}"),
                       "note": f"parcelle {p.code}, {p.area_ha:.2f} ha"})
    for e in agro.equipments.values():
        if e.nomen in ("tractor", "forager", "reaper"):
            memory.append({"kind": "alias", "text": e.name, "ref": f"MAT-{e.code}", "uuid": uid(f"MAT-{e.code}"),
                           "note": "matériel automoteur"})
    for person in agro.people.values():
        memory.append({"kind": "alias", "text": person.name, "ref": f"PERS-{person.code}",
                       "uuid": uid(f"PERS-{person.code}"), "note": person.role})
    hectares = sum(p.area_ha for p in agro.parcels.values())
    data = {
        "format": FORMAT,
        "farm": {"code": FARM_CODE, "name": FARM_NAME, "uuid": uid(FARM_CODE),
                 "agent": {"name": "Duke", "icon": "hibou"}},
        "connections": [
            {"connector": "fourmy", "base_url_env": "DEMO_FOURMY_URL", "farm": uid(FARM_CODE),
             "secret_env": "FOURMY_DEMO_API_KEY"},
            {"connector": "lyvre", "base_url_env": "DEMO_LYVRE_URL", "tenant": "gaec-joulin",
             "secret_env": "LYVRE_DEMO_SERVICE_KEY"},
        ],
        "memory": memory,
        "welcome": (f"Bonjour, je suis Duke, l'assistant du {FARM_NAME} à Saint-Porchaire (Charente-Maritime) : "
                    f"élevage laitier et {hectares:.0f} ha de cultures (blé, maïs ensilage, soja, tournesol, luzerne). "
                    f"Je lis le parcellaire et les interventions dans Fourmy, la comptabilité dans Lyvre. "
                    f"Campagne en cours : {last}. Cette démo est partagée : vos questions sont visibles des autres "
                    "visiteurs, conservées 12 mois pour améliorer l'assistant, et les données sont remises à zéro "
                    "chaque nuit."),
    }
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=120)
