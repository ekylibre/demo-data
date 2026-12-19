# First-Run Demo

It help to populate Ekylibre with real farm data and drive developpement to be more focus on real things.
Each folder contains an agricultural dataset of raw data to import in Ekylibre to create a farm instance.

This First-Run is an open *mirror* dataset of french farm (Gaec JOULIN / 17250 SAINT-PORCHAIRE) with husbandry and crops.

demo folder is for local development and staging purposes

# Démo unifiée Lyvre · Fourmy · Aiffel

Le même GAEC JOULIN (28 parcelles, 112 ha, polyculture-élevage laitier) alimente les démos
[demo.lyvre.org](https://demo.lyvre.org), [demo.fourmy.org](https://demo.fourmy.org) et
[demo.aiffel.org](https://demo.aiffel.org). Les fichiers de chaque outil sont **générés** depuis `demo/` (source
Ekylibre, inchangée) et `sources/` (hypothèses écrites à la main) ; ils ne se modifient pas à la main.

| Dossier | Contenu | Format |
| --- | --- | --- |
| `ref/` | identité de la ferme, identifiants (UUID v5 par code), cas de décalage des dates | `demo-ref/1` |
| `fourmy/` | fixture de la ferme (parcellaire, productions, matériel, intrants, interventions de 3 campagnes, stocks) et positions GPS (`positions.csv`) ; `mini/` : 5 parcelles pour les tests | `fourmy-fixture/1` |
| `lyvre/` | profil, FEC de l'exercice N-2 (`fec/`), pièces des exercices N-1 (`n1/`, saisi puis clos) et N (`n/` : ventes, achats, immobilisations, aides, stocks, écritures ; tiers et catalogue pour les deux), agrégats de contrôle (`expected.json`) | `lyvre-demo/2` |
| `aiffel/` | ferme, agent Duke, connexions (noms des variables d'environnement, jamais de secret), alias de mémoire | `aiffel-demo/1` |
| `demo-data.yml` | manifeste : version, campagnes, formats, SHA-256 de chaque fichier, comptes attendus | |

## Dates

Les données sont écrites pour l'**année de référence 2026** (campagnes 2024, 2025, 2026). Au chargement, chaque
outil décale toutes les dates de `delta = année civile du jour (Europe/Paris) − 2026` ans (un 29 février devient
28 février) ; Lyvre et Aiffel écartent ce qui tombe après aujourd'hui, Fourmy le garde en interventions prévues.
Les cas de test communs sont dans `ref/date-shift-cases.json`. Seules les dates sont décalées : libellés et numéros
visibles ne portent donc pas d'année (« Lait de vache, janvier », « Blé tendre, récolte ») ; `bin/validate.py` le vérifie.

## Régénérer

Prérequis : [uv](https://docs.astral.sh/uv/) (Python ≥ 3.12).

```sh
uv sync
uv run bin/build.py          # régénère ref/, lyvre/, fourmy/, aiffel/ et demo-data.yml
uv run bin/build.py --check  # échoue si un fichier généré diffère
uv run bin/validate.py       # contrôles sans base (sommes, références, FEC équilibrés, confidentialité)
uv run pytest -q
```

La génération est déterministe (aucune date du jour, aléa à graine fixe). Contrôles avec les vrais outils :

- Fourmy : `DATABASE_URL=postgres://… uv run bin/check_fourmy.py` charge la fixture dans une base Fourmy migrée
  (mêmes règles que `loadFixture`) et compare les comptes ;
- Lyvre : `scripts/agri_fixtures/load.py` de Lyvre charge `lyvre/` (profil et FEC) dans une instance au plan agricole.

## Modifier la démo

| Pour changer… | Éditer |
| --- | --- |
| l'assolement de chaque campagne | `sources/parcellaire.yml` |
| un itinéraire technique (dates, doses, matériel, rendements) | `sources/itineraires/<culture>.yml` (voir `_LISEZMOI.md`) |
| les intrants, prix et produits récoltés | `sources/articles.yml` |
| les hypothèses comptables des exercices N et N-1 (`previous_year`) : aides, fermage, MSA, cheptel, investissement, pièces de début janvier | `sources/complements.yml` |

Puis `uv run bin/build.py`, committer les fichiers générés avec la source. La CI (`.github/workflows/build.yml`)
relance les tests, vérifie que la régénération ne change rien et lance `bin/validate.py`, avec le secret
`DEMO_FORBIDDEN_NAMES` (noms qui ne doivent jamais apparaître dans les fichiers publiés).

## Publier une version

Version calendaire `AAAA.MM.N` dans `VERSION`, reprise par le manifeste. Une étiquette Git du même nom publie
l'archive que les outils chargent (ligne de commande ou rechargement) ; la CI refuse une étiquette qui n'est pas la
version du manifeste. Publier ensuite une **release** GitHub de cette étiquette : c'est elle qui définit la
« dernière version » et déclenche le rechargement des démos en ligne.

## Démos en ligne

`.github/workflows/reload-demos.yml` (logique dans `bin/reload_demos.py`) recharge demo.lyvre.org et
demo.fourmy.org en parallèle, puis demo.aiffel.org (qui lit la ferme de Fourmy ; pas rechargé si Fourmy échoue) :

- à chaque release publiée, les trois, à l'étiquette de la release ;
- chaque nuit à 02:30 UTC, à la dernière release : Fourmy et Aiffel rechargés (les dates suivent le jour) ;
  Lyvre se recharge seul à 02:00 et n'est que contrôlé (rechargé si sa version n'est pas la bonne) ;
- à la main (*Run workflow*) : étiquette et démos au choix.

Chaque démo répond `202` à `POST …/reload {"ref"}`, puis la tâche suit `GET …/status` (10 minutes au plus) et
vérifie la version chargée. Résumé dans la page de l'exécution ; en cas d'échec, message Telegram.

| Démo | Routes | Secret du dépôt |
| --- | --- | --- |
| Lyvre | `/api/v1/demo/reload`, `/api/v1/demo/status` | `LYVRE_DEMO_ADMIN_TOKEN` |
| Fourmy | `/api/v1/admin/demo/reload`, `/api/v1/admin/demo/status` | `FOURMY_DEMO_ADMIN_TOKEN` |
| Aiffel | `/demo/reload`, `/demo/status` | `AIFFEL_DEMO_ADMIN_TOKEN` |

Alerte : secrets `TELEGRAM_ALERT_BOT_TOKEN` et `TELEGRAM_ALERT_CHAT_ID` (facultatifs). Adresses : variables
`LYVRE_DEMO_URL`, `FOURMY_DEMO_URL`, `AIFFEL_DEMO_URL` (défaut `https://demo.<outil>.org`). Essai local :

```bash
LYVRE_DEMO_URL=http://localhost:5001 LYVRE_DEMO_ADMIN_TOKEN=… python3 bin/reload_demos.py --ref 2026.12.0 --only lyvre
```

### Recette

`bin/recette.py` vérifie les histoires d'acceptation (US-1 à US-4, US-7) sur les démos en ligne, avec ce que voit
Duke : outils d'agent de Lyvre et MCP de Fourmy, clés `LYVRE_DEMO_SERVICE_KEY` et `FOURMY_DEMO_API_KEY` (avec
les jetons d'administration, il compare aussi les versions chargées). Valeurs attendues : fichiers du dépôt,
décalés au jour. Aucun appel au modèle d'IA ; la qualité des réponses de Duke se juge avec
`python -m aiffel_demo golden` (21 questions types dont celle de l'US-3, vrais tours payés : 21/21 et 0,03 € le
03/12/2026 avec Claude Haiku 5.5).

```bash
LYVRE_DEMO_SERVICE_KEY=… FOURMY_DEMO_API_KEY=… python3 bin/recette.py --markdown recette.md
```

## Confidentialité

Identité réelle de l'exploitation conservée (décision D-1). IBAN, mots de passe et clés sont
neutralisés : IBAN d'exemple de la Banque de France, comptes de démonstration `@ekylibre.org`. Aucune donnée d'une
autre exploitation : les itinéraires viennent d'agrégats anonymes (`bin/analyse_itineraires.py` n'imprime que des
médianes et des effectifs).

# Bugs

Feel free to write issues if needed

# License

This dataset is release under [![License: CC-BY-SA 4.0](https://img.shields.io/badge/License-CC%20BY--SA%204.0-lightgrey.svg)](http://creativecommons.org/licenses/by-sa/4.0/)

[Ekylibre](https://ekylibre.com) is Copyright (C) 2012-2026 Brice Texier, David Joulin, Ekylibre SAS.
Ekylibre is a free software, and may be redistributed under the terms specified in [![License: AGPL v3](https://img.shields.io/badge/License-AGPL%20v3-blue.svg)](http://www.gnu.org/licenses/agpl-3.0).

# Warranty

This dataset is provided "as is" and without any express or implied warranties, including, without limitation, the implied warranties of merchantability and fitness for a particular purpose.
