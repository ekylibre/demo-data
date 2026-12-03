"""Générateur du jeu de démo unifié GAEC JOULIN (conception P-1 à P-14).

Lit `demo/` et `sources/`, puis écrit `ref/`, `lyvre/`, `fourmy/`, `aiffel/` et
`demo-data.yml`. Déterministe : pas d'horloge, graine fixe, tri stable.
"""

REFERENCE_YEAR = 2026
CAMPAIGNS = (2024, 2025, 2026)
FARM_CODE = "GAEC-JOULIN"
FARM_NAME = "GAEC JOULIN"
SEED = 20261202
