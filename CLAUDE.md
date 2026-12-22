# CLAUDE.md

Daily monitoring tool for French (then EU) **public service contracts** for a 2–3 person team.
Deploying on the shared VPS: `docs/DEPLOY-VPS-NGINX.md`.
Full brief: `docs/SPEC.md` (French, authoritative). Source analysis: `docs/ANALYSIS.md`.
Target schema: `docs/SCHEMA.md`.

## Priorities (from the spec)
1. Data quality and coverage first (sources, normalization, dedup), UI second.
2. The tool measures its own coverage (connector health, source overlap, scope-filter audit).
3. Unit of work for users = **procedure** (or lot), not notice.

## Working rules
- Work **phase by phase** (spec §9); stop at each phase's acceptance criteria and report briefly.
- **Never assume an API format**: query the real source, save samples in `tests/fixtures/`,
  write the parser from the samples. Tests for every parser and for dedup.
- One commit per logical step. Ask the user when a structural decision is ambiguous.
- Code, comments, commit messages: **English**. UI and e-mails: **French**.
- Responsible scraping: robots.txt, ToS, identifiable UA, per-domain rate limit, no login/captcha
  bypass. `ted.europa.eu` notice pages sit behind an AWS WAF challenge: do not use them; use the
  daily OJ S packages and the Search API instead.

## Scope rule ("services")
In scope if main nature is services, OR any lot is services, OR main CPV division is 50–98.
Out-of-scope notices are **kept** with `in_scope=false` + `excluded_reason` (`pipeline/scope.py`).

## Architecture
- `src/veille/connectors/` — one class per source/vendor, `fetch_since(cursor)` + `parse(raw)`.
  Connectors never touch the DB. Register new ones in `connectors/__init__.py`.
- `src/veille/pipeline/ingest.py` — raw store → `raw_documents` (unique source+id+hash) → parse
  → `notices` upsert (unique source+notice_id+version) → cursor checkpoint → `connector_runs`.
  Parse errors are recorded per document and never stop a run. `reparse_source` replays raw data.
- `src/veille/storage/raw.py` — content-addressed gzip files `<source>/<h[:2]>/<hash>.gz`.
- `src/veille/worker/` — Postgres job queue (`SKIP LOCKED`) + APScheduler (Europe/Paris).
- `src/veille/api/` — FastAPI. `src/veille/cli.py` — `veille run|reparse|enqueue|worker`.
- Times stored UTC (`timestamptz`), displayed Europe/Paris.

## Key source facts (verified 2026-11-28)
- BOAMP ODS API: offset pagination breaks past ~10k → query per publication day.
  `famille=JOUE` notices are eForms JSON; FNS/MAPA/DSP use BOAMP's own schema (two parsers).
- BOAMP `contractfolderid` == TED `procedure-identifier` → exact BOAMP↔TED dedup key.
- TED Search API v3 is anonymous; 1,830 fields; ITERATION mode for >15k results.

## Phase 1 components
- `connectors/boamp.py` (ODS API, per-day), `connectors/ted.py` (OJ S daily packages, FR only:
  buyer in France or performance place in France).
- `parsers/eforms.py` single eForms parser (BOAMP JSON + TED XML via xmltodict convention);
  `parsers/eforms_pivot.py` mapping; `parsers/boamp_national.py` FNS/MAPA/DSP best effort.
- `pipeline/normalize.py` CPV validation + départements (NUTS3/postcodes) for all sources.
- `pipeline/dedup.py` exact ids → references → fuzzy (pg_trgm); traced links, sticky manual unlink.
- `pipeline/decp.py` DuckDB + COPY import; `pipeline/sirene.py` whitelist only (no personal data).
- `pipeline/quality.py` (`veille stats`) = acceptance metrics; `veille dedup-report` = CSV sample.
- `referentials/` CSV extracts of official CPV/NUTS code lists (`veille refs refresh`).

## Phase 2 components (in progress)
- `auth.py` + `api/auth_routes.py`: Argon2id, server-side sessions (cookie `veille_session`,
  only SHA-256 stored), CSRF = header `X-Requested-With: veille` on non-GET, login throttle.
  `veille users add|passwd|list`. All `/api/*` require login except `/api/auth/login`.
- `pipeline/matching.py`: saved-search pre-selection. Strict filters + topic (CPV hierarchy OR
  keywords). Keywords use `notices.keyword_tsv` (unstemmed, prefix queries) — never the
  stemmed `search_tsv` ("communication" would match "commune").
- `llm/qualify.py`: Claude Haiku (`claude-haiku-5-5`, effort low) JSON-schema output, cache key
  (procedure.version, search.version), daily USD budget (`llm_usage`), feedback few-shot.
  Skipped without ANTHROPIC_API_KEY. Tests never call the real API.
- `pipeline/explore.py` + `api/explore_routes.py`: search engine page (`/`), free text over all
  procedures (words required, "phrases", -exclusions; also matches the buyer name). No LLM.
- `pipeline/agency.py` + `llm/picks.py`: "sélection du jour". Profile = agency site crawl
  (`agency_documents`, weekly) + contracts won (DECP, by `agency_siren`). Haiku triage of every open
  procedure (`agency_fit`, cached per version), then one call a day picks 3 (`daily_picks`).
  References are cited by code (P12, M3) and resolved in code: unknown codes are dropped. Shares
  the daily LLM budget. `veille agency-refresh`, `veille picks [--force]`.
- `api/user_routes.py` (`/api/admin/users`, admins): invitation by e-mail with a temporary password
  (7 days). Until `must_change_password` is cleared, only `/me` and `/me/password` are open.
- Saved searches without keyword, CPV or buyer are not qualified nor put in the digest.
- `web/`: product name **Tracking Market**; identity taken from agence-indivisible.fr (Montserrat +
  Instrument Serif italic, night blue/indigo/orchid, capsules). Fonts are self-hosted (CSP). Saved
  searches are keyword-first, CPV is an advanced option, and need a topic (`hasTopic`).
- `digest/`: Jinja2 (autoescape) HTML + text, hourly scheduler, per-user days/hour.
  `veille digest --user EMAIL --preview FILE` renders without sending.
- Worker chain: connector -> dedup -> awards -> matching -> qualify -> picks (+ sirene); digest hourly.
- Decisions 2026-11-30: supplies with secondary services are out of scope; relaunches are
  linked procedures (`procedure_relations`), earlier one gets status `relaunched`.

## Commands
```bash
uv sync                                   # install
docker compose up -d db                   # local Postgres (pgvector)
uv run alembic upgrade head               # migrate
uv run pytest                             # tests (needs Postgres; VEILLE_TEST_DATABASE_URL)
uv run ruff check src tests migrations && uv run ruff format src tests migrations
docker compose up -d --build              # full stack: db, migrate, api, worker
```
New migration: `uv run alembic revision --autogenerate -m "..."`, then review it by hand.
