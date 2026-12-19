"""Générateur du jeu de démo unifié GAEC JOULIN (conception P-1 à P-14).

Lit `demo/` et `sources/`, puis écrit `ref/`, `lyvre/`, `fourmy/`, `aiffel/` et
`demo-data.yml`. Déterministe : pas d'horloge, graine fixe, tri stable.
"""

REFERENCE_YEAR = 2026
# La campagne en cours est REFERENCE_YEAR ; la suivante (semis d'automne, travaux d'hiver, printemps prévu)
# est générée aussi, pour qu'à toute date la démo montre des interventions faites et à venir (J-1).
CAMPAIGNS = (2024, 2025, 2026, 2027)
FARM_CODE = "GAEC-JOULIN"
FARM_NAME = "GAEC JOULIN"
SEED = 20261202
