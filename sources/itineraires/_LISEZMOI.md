# Itinéraires techniques

Un fichier par code culture (PAC) de `../parcellaire.yml`. Écrits à la main à
partir des agrégats de `bin/analyse_itineraires.py` sur les tenants de
démonstration `demo-mais-innovation` et `demo-innovation` (procédures,
calendriers, doses) : aucune ligne d'une sauvegarde n'est recopiée (J13).

En-tête du fichier : `crop` (code PAC), `name`, `species` (taxonomie), `nature`, `phyto_crop`
(culture du référentiel phyto de Fourmy) et `lexicon_production` (production de référence Lexicon de
l'activité : Fourmy en tire la culture du référentiel IFT ; liste fermée contrôlée par `bin/validate.py`).

Champs d'une étape :

| Champ | Sens |
| --- | --- |
| `procedure` | code de procédure Ekylibre (catalogue de Fourmy) |
| `label` | libellé de l'intervention |
| `year` | année relative à la campagne (récolte) : -1 pour un semis d'automne |
| `window` | fenêtre de dates `MM-JJ` ; le générateur tire un jour dans la fenêtre |
| `hours_per_ha` | durée de travail par hectare (au moins 1 h par chantier) |
| `tools`, `doers` | codes de matériels et de personnes (alamano) |
| `inputs` | intrants : article, dose, unité de dose |
| `outputs` | récolte : article, rendement, unité, écart relatif tiré au hasard |
| `share` | part des parcelles concernées (tirage à graine fixe), 1 par défaut |
| `when` | `first_year` (implantation) ou `established` (années suivantes) |
| `repeat` | nombre de passages identiques dans la fenêtre (coupes de fourrage) |
| `purposes` | motifs de traitement (herbicide, fungicide, insecticide…) |

Les parcelles d'une même culture et d'une même fenêtre sont regroupées en un
chantier (une intervention, plusieurs parcelles cibles) quand elles tombent le
même jour, comme dans la saisie d'Ekylibre.
