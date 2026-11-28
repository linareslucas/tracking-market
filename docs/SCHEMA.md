# Schéma de base de données (proposition v1)

PostgreSQL 16 avec les extensions `vector`, `pg_trgm` et `unaccent`. Toutes les dates sont en `timestamptz` (UTC). Les montants sont en `numeric(18,2)`, avec la devise en `char(3)`.
Légende : **[P0]** créé en phase 0, **[P1]**, **[P2]**… créé dans la phase correspondante. Les colonnes `created_at` et `updated_at` sont implicites.

## Écarts proposés par rapport au spec §4
1. **Identifiants de procédure** : au lieu des colonnes `ted_procedure_id`, `boamp_id` et `other_ids`, une table `procedure_identifiers(scheme, value)` avec une contrainte d'unicité. L'appariement exact devient un simple `JOIN` indexé, et une procédure peut porter plusieurs identifiants (UUID eForms, `idweb` BOAMP, référence acheteur, identifiant de plateforme…).
2. **`sources_seen[]`** est remplacé par une table `procedure_sources(procedure_id, source, first_seen_at, last_seen_at, notice_count)`. Elle est plus simple à agréger pour le dashboard de recouvrement (§8).
3. **Traçabilité des fusions** : la table `notice_procedure_links` enregistre méthode, score et date, avec une colonne `reverted_at`. Une fusion réversible revient à révoquer le lien puis à recalculer la procédure.
4. **Avis hors périmètre** : ils sont **conservés** dans `notices`, avec `in_scope=false` et `excluded_reason`, mais ne donnent pas lieu à une procédure. Cela coûte peu (environ 45 % du volume) et permet de changer la règle « services » puis de retraiter sans re-télécharger.
5. **DECP** : une table de préparation dédiée, `decp_contracts`, reflet du Parquet (environ 1,5 million de lignes). Les `awards` sont dérivés de cette table et des avis d'attribution.
6. **Curseurs** : une table `connector_state`, distincte de `connector_runs`.

## Ingestion
**`raw_documents`** [P0] — stockage brut immuable
| colonne | type | note |
|---|---|---|
| id | bigserial PK | |
| source | text | `boamp`, `ted`, `decp`… |
| source_id | text | `idweb`, numéro de publication TED, nom de fichier… |
| url | text | |
| fetched_at | timestamptz | |
| content_hash | char(64) | sha256 du contenu non compressé |
| content_type | text | `application/json`, `application/xml`, `text/html` |
| storage_path | text | `<source>/<hash[0:2]>/<hash>.gz` (adressage par contenu : écriture idempotente, synchronisation S3 simple) |
| size_bytes | int | |
| parse_status | text | `pending` / `ok` / `error` / `skipped` |
| parse_error | text | |
| parser_version | text | permet de retraiter quand le parseur évolue |
| | | **UNIQUE (source, source_id, content_hash)** : idempotence |

**`connector_state`** [P0] : connector PK, cursor jsonb, updated_at.
**`connector_runs`** [P0] : id, connector, mode (`incremental` / `backfill` / `reparse`), started_at, ended_at, status (`running` / `success` / `partial` / `failed`), items_fetched, items_new, items_failed, error_log, stats jsonb.
**`jobs`** [P0] : file de tâches dans PostgreSQL (`SELECT … FOR UPDATE SKIP LOCKED`). Colonnes : id, kind, payload jsonb, status, run_at, attempts, max_attempts, last_error, locked_by, locked_at.

## Avis
**`notices`** [P0, enrichie en P1]
| colonne | type | note |
|---|---|---|
| id | bigserial PK | |
| raw_document_id | FK raw_documents | |
| source, source_notice_id, version | text, text, int | **UNIQUE (source, source_notice_id, version)** |
| notice_type | enum | `pin`, `contract_notice`, `corrigendum`, `award`, `cancellation`, `modification`, `other` |
| notice_subtype | text | type d'origine (`cn-standard`, `APPEL_OFFRE/STANDARD`…) |
| published_at | timestamptz | |
| language | char(2) | |
| title, description | text | texte nettoyé (sans HTML) |
| buyer_id | FK organizations | |
| buyer_name_raw, buyer_siret_raw | text | conservés même sans enrichissement |
| procedure_identifier | text | ContractFolderID eForms quand il existe |
| related_notice_ids | text[] | `annonce_lie`, avis précédent… |
| url | text | |
| deadline_at | timestamptz | |
| estimated_value, currency | numeric, char(3) | |
| procedure_type | text | normalisé : `open`, `restricted`, `negotiated`, `adapted` (MAPA), `competitive_dialogue`… |
| contract_nature | text[] | `services`, `works`, `supplies` |
| cpv_main, cpv_additional | text, text[] | 8 chiffres, validés |
| cpv_inferred, cpv_confidence | bool, real | |
| nuts_codes, postcodes, departments | text[] | |
| lots_json | jsonb | lots tels que parsés (matérialisés dans `lots` au niveau procédure) |
| in_scope | bool | filtre « services » |
| excluded_reason | text | `nature_works`, `nature_supplies`, `cpv_out_of_range`… |
| payload_json | jsonb | champs non mappés |
| search_tsv | tsvector | colonne générée : `french` + `unaccent` sur titre et description (index GIN) |

**`notice_procedure_links`** [P1] : notice_id, procedure_id, method (`exact_id`, `related_notice`, `fuzzy`, `manual`), score, reason jsonb, created_at, reverted_at. Un seul lien actif par avis (index unique partiel `WHERE reverted_at IS NULL`).
**`dedup_candidates`** [P1] : file « à vérifier » avec notice_id, procedure_id candidate, score, features jsonb, status (`pending` / `accepted` / `rejected`), reviewed_by, reviewed_at.

## Procédures
**`procedures`** [P1] : id, canonical_title, buyer_id, status (`planned`, `open`, `closed`, `awarded`, `cancelled`, `unsuccessful`), first_seen_at, last_updated_at, deadline_at, estimated_value, currency, cpv_main, cpv_all text[], nuts_codes text[], departments text[], procedure_type, contract_nature text[], version int (incrémentée à chaque nouvel avis rattaché, sert de clé de cache LLM), summary jsonb (synthèse IA).
**`procedure_identifiers`** [P1] : procedure_id, scheme (`eforms_cfid`, `boamp_idweb`, `ted_pub`, `buyer_ref`, `platform:<éditeur>`), value. **UNIQUE (scheme, value)**.
**`procedure_sources`** [P1] : procedure_id, source, first_seen_at, last_seen_at, notice_count. PK (procedure_id, source).
**`lots`** [P1] : id, procedure_id, lot_key (`LOT-0001` ou numéro BOAMP), title, description, cpv_main, cpv_additional[], estimated_value, nature, status. UNIQUE (procedure_id, lot_key).
**`documents`** [P3] : id, procedure_id, kind, url, requires_login, fetched_path, fetched_at.

## Organisations et attributions
**`organizations`** [P1] : id, siret (unique, validé par Luhn), siren, name, normalized_name (index trigramme), kind (`buyer` / `supplier` / `both`), legal_form, naf, address jsonb, postcode, city, department, nuts, sirene_json, sirene_fetched_at.
**`organization_aliases`** [P1] : organization_id, alias_normalized (pour les acheteurs sans SIRET).
**`decp_contracts`** [P1] : uid PK, id_marche, buyer_siret, supplier_id, supplier_id_type, object, amount, cpv, procedure, duration_months, notified_at, framework_id, location_code, raw jsonb, imported_at, matched_procedure_id, match_method, match_score.
**`awards`** [P1] : id, procedure_id, lot_id, supplier_id, amount, currency, award_date, duration_months, source (`notice` / `decp`), notice_id, decp_uid, estimated_end_date (colonne générée, utilisée pour la vue « marchés à renouveler »).

## Référentiels [P1]
`cpv_codes` (code PK, label_fr, label_en, parent_code, division, level) · `nuts_codes` (code, label, level, parent) · `departments` (code, name, region_code, nuts3).

## Plateformes [P3]
**`platforms`** : id, vendor (`atexo`, `aws`, `place`…), base_url (unique), name, buyers_covered jsonb, status (`active` / `error` / `never` / `disabled`), last_success_at, avg_daily_volume, discovered_from (`boamp_url_profil` / `manual`), robots_ok, notes.

## Application [P2]
`users` (email unique, password_hash argon2, name, digest_days, digest_enabled) · `sessions` · `saved_searches` (owner_id, shared bool, name, filters jsonb, keywords jsonb, nl_description, version) · `search_synonyms` · `search_matches` (search_id, procedure_id, procedure_version, search_version, prefilter_reason, score, summary, why, red_flags jsonb, model, created_at ; UNIQUE (search_id, procedure_id, procedure_version, search_version) = cache) · `match_feedback` (user_id, search_id, procedure_id, relevant bool, note) · `procedure_user_state` (procedure_id, status, assigned_to, favorite, read_by jsonb) · `comments` · `digests_sent` (user_id, sent_at, items jsonb, status).

## IA et coûts [P2]
`notice_embeddings` (procedure_id, model, dim, vector, text_hash ; index HNSW) · `llm_usage` (day, provider, model, purpose, input_tokens, output_tokens, cost_eur), qui sert au plafond quotidien.

## Index principaux
GIN sur `notices.search_tsv` ; GIN trigramme sur `procedures.canonical_title` et `organizations.normalized_name` ; B-tree sur `notices(published_at)`, `notices(procedure_identifier)`, `procedures(deadline_at)`, `procedures(status)` ; GIN sur `procedures.cpv_all` et `departments` ; HNSW sur `notice_embeddings.vector`.
