# Veille marchés publics de services

Outil de veille quotidienne des marchés publics de services (BOAMP, TED, DECP, profils d'acheteurs).
Spécification : [`docs/SPEC.md`](docs/SPEC.md). Analyse des sources : [`docs/ANALYSIS.md`](docs/ANALYSIS.md). Schéma : [`docs/SCHEMA.md`](docs/SCHEMA.md).

**État actuel : phase 1 (données officielles).** Connecteurs BOAMP et TED (France), import DECP, enrichissement SIRENE, référentiels CPV/NUTS, dédoublonnage multi-sources.

## Installation sur le VPS

Voir [`docs/DEPLOY.md`](docs/DEPLOY.md) : un script (`deploy/install.sh`) installe tout (Docker, Caddy HTTPS, pare-feu, fail2ban, sauvegardes) pour `tracking-market.agence-indivisible.fr`.

## Démarrage local

Prérequis : Docker et Docker Compose. Pour développer hors Docker : [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env
```

```bash
docker compose up -d --build
```

```bash
curl localhost:8000/health
```

Cette commande démarre `db` (PostgreSQL 16 + pgvector), `migrate` (Alembic, qui s'exécute une fois), `api` (FastAPI, port 8000) et `worker` (planificateur Europe/Paris + file de tâches).

Lancer un connecteur à la main, ou le mettre dans la file du worker :

```bash
docker compose exec api veille run dummy
```

```bash
docker compose exec api veille enqueue dummy --backfill-days 90
```

## Commandes principales

| Commande | Rôle |
|---|---|
| `veille run boamp` / `veille run ted` | collecte incrémentale (`--backfill-days 90` pour un rattrapage, sans déplacer le curseur) |
| `veille dedup` | rattache les avis aux procédures (`--recompute` recalcule les agrégats) |
| `veille awards` | reconstruit les attributions à partir des avis |
| `veille decp` | télécharge et importe les DECP consolidées (services), puis les rattache aux procédures |
| `veille sirene` | enrichit les organisations qui ont un SIRET |
| `veille refs load` / `veille refs refresh` | charge ou régénère les référentiels CPV, NUTS et départements |
| `veille stats` | indicateurs de qualité et de couverture (taux de parsing, remplissage, audit du filtre, recouvrement) |
| `veille dedup-report` | échantillon CSV des fusions, à valider à la main |
| `veille reparse <connecteur>` | retraite le stock brut avec le parseur courant |

Le worker enchaîne tout seul : collecte, puis dédoublonnage, attributions et SIRENE. Les DECP sont importées chaque jour à 7 h 45.

## Développement

```bash
uv sync
```

```bash
docker compose up -d db
```

```bash
uv run pytest
```

Les tests créent une base `veille_test` sur le PostgreSQL local. On peut en changer avec `VEILLE_TEST_DATABASE_URL`.

## Ajouter un connecteur

1. Interroger réellement la source, puis enregistrer des échantillons dans `tests/fixtures/<source>/`.
2. Créer `src/veille/connectors/<source>.py` avec une classe qui hérite de `Connector` :
   - `fetch_since(cursor, backfill_from=None)` produit des `RawItem` (octets bruts + `checkpoint`, c'est-à-dire le curseur à enregistrer une fois l'élément stocké) ;
   - `parse(raw)` renvoie une liste de `NormalizedNotice`, et lève une exception si l'entrée est invalide.
3. L'enregistrer dans `REGISTRY` (`src/veille/connectors/__init__.py`) et lui donner un horaire dans `CONNECTOR_SCHEDULES` (`src/veille/worker/runner.py`).
4. Écrire les tests du parseur à partir des échantillons.

Le pipeline gère le stockage brut, l'idempotence, les curseurs, le filtre « services » et le suivi des exécutions. Si un parseur évolue, `veille reparse <connecteur>` retraite tout l'historique brut sans rien re-télécharger.

## Sources et licences

Les données BOAMP (DILA), TED (Office des publications de l'UE), DECP et SIRENE sont publiées sous licence ouverte (Licence Ouverte Etalab 2.0 / réutilisation de la Commission européenne).
