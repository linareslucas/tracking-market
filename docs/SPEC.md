# Prompt de développement — Outil de veille des marchés publics de services

> À donner à Claude Code au démarrage du projet (dans un dépôt vide). Ce document sert à la fois de brief et de spécification. Claude Code doit le copier dans le dépôt sous `docs/SPEC.md` et créer un `CLAUDE.md` qui le résume.

---

## 0. Ta mission

Tu vas concevoir et développer, phase par phase, un outil de **veille quotidienne des marchés publics de services** en France (puis en Europe), comparable à Nukema ou J360, pour une **équipe de 2 à 3 personnes**. L'outil collecte chaque jour les avis publiés sur de nombreuses sources, les normalise dans une base unique, les dédoublonne, les enrichit, les compare aux recherches enregistrées par chaque utilisateur et envoie un **digest à 7 h (heure de Paris)**.

La priorité absolue est la **qualité et l'exhaustivité de la donnée** (couverture des sources, normalisation, dédoublonnage), avant l'interface. L'outil doit aussi **mesurer sa propre couverture** pour qu'on puisse juger de son objectivité.

### Règles de travail
- Travaille **phase par phase** (section 9). Ne passe à la phase suivante que lorsque les critères d'acceptation sont remplis, et fais-moi un compte rendu court à chaque fin de phase.
- **Ne suppose jamais le format d'une API** : avant de coder un connecteur, interroge réellement la source (documentation officielle et appels de test), enregistre des échantillons dans `tests/fixtures/` et écris le parseur à partir de ces échantillons.
- Écris des tests pour chaque parseur et pour le dédoublonnage. Fais un commit par étape logique.
- Quand une décision est structurante et ambiguë, pose-moi la question au lieu de trancher seul.
- Tout le code, les commentaires et les messages de commit sont en anglais. L'interface et les e-mails sont en français.

---

## 1. Contexte métier

- **Périmètre** : uniquement les **marchés de services**. Un avis est retenu si sa nature principale est « services », **ou** si au moins un lot est de nature services, **ou** si un code CPV principal relève des divisions 50 à 98. Les marchés de travaux et de fournitures purs sont exclus dès l'ingestion, mais on garde un indicateur `excluded_reason` pour pouvoir auditer ce filtre.
- **Types d'avis à suivre** : avis de pré-information, avis de marché, rectificatifs, avis d'attribution et résultats, annulations ou infructuosités.
- **Cycle de vie d'une procédure** : un même marché donne lieu à plusieurs avis (initial → rectificatif(s) → attribution) et paraît souvent sur plusieurs sources (BOAMP + JOUE/TED + profil d'acheteur). L'unité de travail pour l'utilisateur est la **procédure** (ou le lot), pas l'avis.

---

## 2. Sources de données (par cercles de priorité)

### Cercle 1 — sources officielles structurées (phase 1)
| Source | Contenu | Accès (à vérifier en direct) |
|---|---|---|
| **BOAMP** (DILA) | Avis nationaux, MAPA, attributions, plus les avis JOUE pour la France | API open data BOAMP (data.gouv.fr « API BOAMP ») et flux open data `https://echanges.dila.gouv.fr/OPENDATA/BOAMP/`. Publication 2 fois par jour, 7 j/7. Avis au format eForms depuis 2024. |
| **TED** (JOUE) | Avis européens au-dessus des seuils, France + UE | Search API v3 anonyme : `POST https://api.ted.europa.eu/v3/notices/search` (expert query). Limite d'environ 15 000 résultats en mode pagination, donc requêtes **incrémentales par date de publication**. Respecter la fair usage policy. |
| **DECP** | Données essentielles des marchés **attribués** (titulaire, montant, durée, date de notification) | Jeu consolidé « DECP consolidées (format tabulaire) » sur data.gouv.fr (Parquet, mis à jour quasi quotidiennement). Sert à l'intelligence concurrentielle et à la détection des marchés à renouveler. |
| **SIRENE** | Référentiel entreprises et acheteurs | API Recherche d'entreprises / base SIRENE (enrichissement par SIRET). |

### Cercle 2 — profils d'acheteurs (phases 3 et 4)
Plusieurs milliers de plateformes, qui tournent sur un petit nombre de logiciels éditeurs. **Règle d'architecture : un connecteur par éditeur (gabarit de site), pas un par site.** Chaque connecteur éditeur prend en entrée une liste d'instances (URL).
- Priorité indicative à confirmer avec moi en phase 3 : **PLACE** (État), **Atexo/LocalTrust** (nombreuses régions et collectivités), **AWS / marches-publics.info**, **Dematis / e-marchespublics**, **Achatpublic**, **Maximilien**, **Mégalis Bretagne**, **Omnikles**, **Klekoon**, **Marchés Sécurisés**.
- Maintenir un **registre des plateformes** en base (`platforms` : éditeur, URL, acheteurs couverts, statut, dernier succès, volume moyen).
- Scraping responsable : respecter robots.txt et les CGU, user-agent identifiable, cadence limitée par domaine, cache, aucun contournement d'authentification ni de captcha. Les DCE derrière un compte ne sont **pas** téléchargés automatiquement en V1.

### Cercle 3 — compléments (phase 5+)
APProch (projets d'achats à venir), portails nationaux européens sous les seuils, journaux d'annonces légales. À ne pas implémenter sans mon accord.

---

## 3. Architecture cible

```
            ┌──────────── Scheduler (Europe/Paris) ────────────┐
            │                                                   │
[Connecteurs] ──► [Stockage brut] ──► [Normalisation] ──► [Enrichissement & dédoublonnage]
 API / flux /      fichiers bruts      modèle pivot         SIRENE, CPV IA, fusion
 scraping          horodatés           eForms/OCDS          multi-sources, liens DECP
                                                                  │
                                                                  ▼
                                   [Matching recherches] ──► [Qualification LLM]
                                                                  │
                                         ┌────────────────────────┴───────────┐
                                         ▼                                    ▼
                                  [Digest 7 h e-mail]              [Application web équipe]
                                                                   + Dashboard couverture
```

### Principes
1. **Connecteurs isolés** : une interface commune (`fetch_since(cursor) -> raw items`, `parse(raw) -> NormalizedNotice`), chaque connecteur ayant son état (curseur) en base. Une panne d'un connecteur ne bloque jamais les autres.
2. **Stockage brut immuable** : chaque élément récupéré est conservé tel quel (XML, JSON, HTML), compressé, avec source, URL, date de collecte et hash. Cela permet de **retraiter tout l'historique** quand un parseur évolue, sans re-télécharger.
3. **Idempotence** : relancer une collecte ne crée jamais de doublon (clé d'unicité source + identifiant source + version).
4. **Incrémental partout** : chaque job ne traite que le nouveau depuis le dernier curseur, avec un mode « backfill » paramétrable (par exemple les 90 derniers jours).

---

## 4. Modèle de données (PostgreSQL)

Modèle pivot **aligné sur eForms et OCDS** (noms de champs inspirés d'OCDS). Tables minimales :

- `raw_documents` : id, source, source_id, url, fetched_at, content_hash, storage_path, parse_status, parse_error.
- `notices` (avis) : id, raw_document_id, source, source_notice_id, notice_type (pin, contract_notice, corrigendum, award, cancellation), published_at, language, title, description, buyer_id, procedure_id, url, deadline_at, estimated_value, currency, procedure_type, cpv_main, cpv_additional[], nuts_codes[], postcodes[], contract_nature, version, payload_json (champs non mappés).
- `procedures` (entité dédoublonnée) : id, canonical_title, buyer_id, status (open, closed, awarded, cancelled), first_seen_at, last_updated_at, deadline_at, estimated_value, cpv_main, location, ted_procedure_id, boamp_id, other_ids jsonb, `sources_seen[]` (liste des sources où elle a été vue, avec la date de première détection par source).
- `lots` : id, procedure_id, lot_number, title, description, cpv, estimated_value, nature.
- `organizations` : id, siret, siren, name, normalized_name, type (buyer, supplier), address, nuts, enrichissement SIRENE.
- `awards` : id, procedure_id, lot_id, supplier_id, amount, award_date, duration_months, source (notice ou DECP).
- `documents` : id, procedure_id, kind (dce, rc, ccap, cctp…), url, requires_login, fetched_path.
- `platforms` : registre des profils d'acheteurs (voir section 2).
- `connector_runs` : id, connector, started_at, ended_at, status, items_fetched, items_new, items_failed, error_log.
- `notice_embeddings` : procedure_id, model, vector (pgvector).
- Côté application : `users`, `saved_searches`, `search_matches` (score, explication, date), `procedure_user_state` (statut : nouveau / à étudier / go / no-go / répondu / gagné / perdu, assigné à, favori), `comments`, `digests_sent`.

Les migrations sont gérées avec Alembic. Index plein texte français (`tsvector`, configuration `french` + `unaccent`) sur titre et description.

---

## 5. Normalisation, enrichissement et dédoublonnage

- **Normalisation** : dates en UTC (affichage en Europe/Paris), montants en décimal + devise, CPV validés contre le référentiel officiel (à importer), NUTS et départements, SIRET validé (Luhn), textes nettoyés (HTML → texte).
- **CPV manquants ou douteux** : inférence par LLM ou par embeddings à partir du titre et de la description, avec un champ `cpv_inferred=true` et un score de confiance.
- **Dédoublonnage multi-sources** (critique) :
  1. Correspondance exacte d'identifiants (identifiant de procédure TED/eForms, référence BOAMP citée dans l'avis TED et inversement, référence acheteur).
  2. Sinon, appariement flou : même SIRET acheteur (ou nom normalisé), similarité de titre (trigrammes `pg_trgm` + embeddings), date limite identique ou proche, CPV compatible.
  3. Chaque fusion est **tracée** (`merge_reason`, score) et réversible. Les cas incertains alimentent une file « à vérifier ».
- **Rattachement des attributions** : relier les avis d'attribution et les lignes DECP à la procédure d'origine (identifiant, acheteur + objet + dates).
- **Marchés à renouveler** : à partir des DECP (date de notification + durée), calculer une date d'échéance estimée et proposer une vue « marchés qui arrivent à échéance dans les 6 à 18 mois » dans les CPV suivis.

---

## 6. Recherches personnalisées et pertinence

Chaque utilisateur crée des **recherches enregistrées** (partageables avec l'équipe), avec :
- **Filtres stricts** : CPV (avec héritage hiérarchique : choisir `72000000` inclut ses sous-codes), zones (départements, régions, NUTS, France entière, pays UE), fourchette de montant, types de procédure, types d'avis, acheteurs ciblés ou exclus, date limite minimale (par exemple au moins 10 jours restants).
- **Mots-clés** : inclusion (ET / OU), exclusion, expressions exactes, avec une liste de synonymes éditable.
- **Description en langage naturel** de ce qu'on cherche (par exemple « prestations de conseil en organisation pour des collectivités, pas de formation pure ») : elle sert à la recherche sémantique et à la qualification LLM.

### Pipeline de matching (exécuté après chaque ingestion et avant le digest)
1. Pré-filtrage SQL (filtres stricts + plein texte OU similarité vectorielle au-dessus d'un seuil, pour **ne pas rater** les avis mal rédigés).
2. **Qualification LLM** des candidats : score 0 à 100, résumé en 3 lignes (objet, acheteur, montant, date limite), **« pourquoi cet avis correspond »**, signaux d'alerte (allotissement, visite obligatoire, délai court, références exigées). Mettre les résultats en cache par (procédure, version, recherche).
3. **Boucle de feedback** : boutons « pertinent / non pertinent » enregistrés et réinjectés comme exemples (few-shot) dans le prompt de qualification de la recherche concernée.

Le fournisseur LLM et le modèle d'embeddings sont **configurables** (variables d'environnement) ; prévoir l'API Anthropic par défaut. Suivre les coûts (tokens par jour) dans le dashboard et plafonner le budget quotidien via la configuration.

---

## 7. Restitution

### Digest quotidien (7 h 00, Europe/Paris, du lundi au vendredi par défaut, réglable par utilisateur)
- Par recherche : nouveaux avis triés par score, chacun avec son résumé, l'acheteur, le montant, la date limite et un lien vers la fiche.
- Section « Suivi » : rectificatifs, attributions et changements de date limite sur les procédures marquées « à étudier » ou « go ».
- Section « Dates limites dans les 7 jours ».
- E-mail HTML sobre et lisible sur mobile, avec un lien vers l'application.

### Application web (équipe de 2 à 3 personnes)
- Authentification simple (e-mail + mot de passe, sessions sécurisées), pas de multi-tenant.
- **Fil de résultats** par recherche, avec filtres rapides, tri (score, date limite, montant, date de publication) et marquage lu / non lu.
- **Fiche procédure** : synthèse IA, tous les avis et leurs versions (historique des rectificatifs), lots, documents, sources où le marché a été vu, acheteur (historique de ses marchés passés et attributaires via les DECP), statut, assignation et commentaires.
- **Pipeline** (vue kanban des statuts).
- **Veille concurrentielle** : recherche d'une entreprise ou d'un acheteur, marchés gagnés, montants, marchés à renouveler.
- **Dashboard de couverture** (voir section 8).
- Interface ergonomique et rapide : densité d'information élevée, raccourcis clavier, export CSV/Excel.

---

## 8. Mesure de la couverture (objectivité)

- **Santé des connecteurs** : par source et par jour, nombre d'éléments collectés, nouveaux et en erreur, plus la durée. **Alerte e-mail** à l'équipe si un connecteur échoue ou passe sous 30 % de son volume moyen sur 7 jours (signe d'un site modifié).
- **Taux de recouvrement entre sources** : part des procédures vues sur le BOAMP/TED retrouvées aussi sur un profil d'acheteur, et inversement. Les procédures vues **uniquement** sur un profil d'acheteur mesurent la valeur ajoutée du cercle 2.
- **Couverture des plateformes** : nombre de plateformes du registre actives, en erreur ou jamais collectées.
- **Audit du filtre « services »** : volume exclu par motif.

---

## 9. Plan de développement par phases

### Phase 0 — Socle
Dépôt, `CLAUDE.md`, Docker Compose, PostgreSQL + pgvector, Alembic, configuration via `.env`, logs structurés, CI de tests, squelette du framework de connecteurs et du stockage brut.
**Acceptation** : `docker compose up` démarre la stack en local, et un connecteur factice passe par toute la chaîne avec ses tests.

### Phase 1 — Données officielles
Connecteurs BOAMP et TED (incrémental + backfill sur 90 jours), import DECP consolidées, référentiels CPV et NUTS, normalisation, filtre « services », dédoublonnage BOAMP ↔ TED, enrichissement SIRENE.
**Acceptation** : backfill de 90 jours sans erreur bloquante, taux de parsing supérieur à 98 % par source, rapport de dédoublonnage sur un échantillon que je validerai manuellement.

### Phase 2 — Recherches, matching, digest, application minimale
Authentification, recherches enregistrées, matching hybride (SQL + plein texte + vecteurs), qualification LLM, digest de 7 h, fil de résultats, fiche procédure, statuts et commentaires, dashboard de santé des connecteurs.
**Acceptation** : l'équipe reçoit un digest exploitable pendant 5 jours ouvrés consécutifs, et le feedback est enregistré.
**→ Mise en production sur le VPS à la fin de cette phase.**

### Phase 3 — Profils d'acheteurs (1)
Registre des plateformes, framework de scraping (Playwright, cadence par domaine, cache, détection de changement de gabarit), connecteurs PLACE + 2 éditeurs majeurs (à choisir avec moi d'après les volumes), dédoublonnage étendu, indicateurs de recouvrement.
**Acceptation** : au moins 3 connecteurs stables sur 7 jours, avec mesure de la part de procédures trouvées uniquement par ces sources.

### Phase 4 — Profils d'acheteurs (2) et intelligence concurrentielle
Éditeurs suivants, vues acheteur / concurrent, marchés à renouveler, exports.

### Phase 5 — Europe et analyse des DCE (sur validation)
Portails nationaux UE, téléchargement des DCE publics et analyse IA (critères, pièces exigées, aide au go / no-go).

---

## 10. Stack technique et hébergement (VPS OVH)

- **Backend** : Python 3.12, FastAPI, SQLAlchemy 2 + Alembic, Pydantic.
- **Jobs** : un service `worker` dédié avec planificateur (APScheduler ou équivalent léger, fuseau Europe/Paris) et file de tâches persistée dans PostgreSQL. Pas de Kubernetes ni de broker lourd : on reste simple et adapté à un seul VPS.
- **Scraping** : httpx pour les API et les pages statiques, Playwright (Chromium headless) seulement quand c'est nécessaire.
- **Base** : PostgreSQL 16 + pgvector + pg_trgm + unaccent.
- **Frontend** : Next.js (ou une alternative plus légère si tu la justifies), TypeScript, composants sobres.
- **Déploiement** : Docker Compose sur le VPS, reverse proxy **Caddy** (HTTPS automatique), utilisateur non root, pare-feu (ports 80, 443 et SSH uniquement), fail2ban.
- **E-mails** : SMTP configurable (OVH ou Brevo), avec SPF/DKIM documentés.
- **Sauvegardes** : `pg_dump` quotidien + stockage brut synchronisés vers OVH Object Storage (compatible S3), rétention de 30 jours, procédure de restauration testée et documentée.
- **Ressources** : vérifie la RAM et le CPU du VPS au début et dimensionne en conséquence (Playwright et les embeddings sont les postes gourmands). Si le VPS est modeste, privilégie des embeddings via API plutôt qu'un modèle local.
- **Documentation** : `README` (installation, déploiement, ajout d'un connecteur, ajout d'une plateforme au registre), runbook d'exploitation (que faire quand un connecteur casse).

---

## 11. Conformité

- Les données BOAMP, TED et DECP relèvent de licences ouvertes : citer les sources dans l'application.
- Les DECP et SIRENE peuvent contenir des données personnelles (entrepreneurs individuels) : usage limité à la veille, pas de revente ni de profilage, et une mention RGPD dans l'application.
- Scraping : respect des CGU et de robots.txt, aucune collecte derrière authentification sans accord explicite.

---

## 12. Premier livrable attendu

Avant d'écrire du code applicatif, présente-moi :
1. ton analyse des API BOAMP et TED (appels réels effectués, champs disponibles, limites rencontrées) ;
2. le schéma de base de données détaillé ;
3. les éventuelles questions ou désaccords avec cette spécification.

Puis attaque la phase 0.
