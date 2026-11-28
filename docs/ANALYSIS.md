# Analyse des sources — appels réels du 28/11/2026

Tous les chiffres ci-dessous viennent d'appels réels faits le 28/11/2026. Les échantillons
sont dans `tests/fixtures/`.

## 1. BOAMP

### Deux points d'accès
| Accès | Format | Usage retenu |
|---|---|---|
| API Opendatasoft `https://boamp-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/boamp/records` | JSON : champs indexés + `donnees` (l'avis complet converti en JSON) + `gestion` | **Source principale** (incrémental par `dateparution`) |
| Flux DILA `https://echanges.dila.gouv.fr/OPENDATA/BOAMP/AAAA/MM/JJ/<idweb>.xml` | Un XML par avis, rangé par jour | **Secours / contrôle** : XML d'origine, utile si l'API ODS est en panne |

- **Volume** : 1 731 339 avis au total. Sur 90 jours : 29 964 avis, soit 120 à 540 par jour (moins le week-end). La publication a lieu 7 jours sur 7.
- **Quota** : en-têtes `X-RateLimit-Limit: 2000000` par jour, remis à zéro à minuit UTC. On est très loin de la limite.
- **Pagination** : avec `offset` au-delà d'environ 10 000, l'appel échoue systématiquement (limite connue d'Opendatasoft). Comme une journée compte moins de 600 avis, on fait **une requête par jour de publication**, ou on passe par `/exports/json?where=dateparution=date'…'` (sans limite, mais lent : 8 Mo et environ 2 minutes pour une journée).
- **Champs indexés utiles** : `idweb`, `contractfolderid`, `famille` (JOUE / FNS / MAPA / DSP / DIVERS), `nature` (APPEL_OFFRE, ATTRIBUTION, RECTIFICATIF, ANNULATION, PRE-INFORMATION, MODIFICATION, EX_ANTE_VOLONTAIRE…), `etat` (INITIAL / RECTIFICATIF / ANNULATION / MODIFICATION), `type_marche[]` (SERVICES / FOURNITURES / TRAVAUX, **en liste** car un avis peut en avoir plusieurs), `dateparution`, `datelimitereponse`, `code_departement[]`, `nomacheteur`, `titulaire`, `descripteur_code[]` (thésaurus BOAMP, **pas** des CPV), `annonce_lie[]` (avis liés : initial ↔ rectificatif), `url_avis`.
- **Taux de valeurs nulles** sur une journée (449 avis) : `datelimitereponse` 36 %, `contractfolderid` 40 % (absent des avis nationaux), `annonce_lie` 61 %, `type_procedure` 9 %, `type_marche` 0 %.

### Deux schémas dans `donnees` (point structurant)
| `famille` | Racine de `donnees` | Schéma | Part (90 j) |
|---|---|---|---|
| JOUE | `EFORMS` | **eForms UBL** converti en JSON | 58 % |
| FNS (formalisé national) | `FNSimple` | schéma propre au BOAMP | 35 % |
| MAPA | `MAPA` | schéma propre au BOAMP | 6 % |
| DSP | `DSP` | schéma propre au BOAMP | < 1 % |

Il faut donc **deux parseurs BOAMP** : un parseur eForms (partageable avec TED) et un parseur pour le schéma national (`source_schema` = 3.2.5 sur toute la période). Dans le schéma national, le CPV se trouve dans `natureMarche.codeCPV.objetPrincipal.classPrincipale` et le SIRET de l'acheteur dans `organisme.codeIdentificationNational`.

### Répartition sur 90 jours
- `type_marche` : SERVICES 16 203, TRAVAUX 7 048, FOURNITURES 6 309, nul 404 (pour ces derniers, on se rabat sur le CPV).
- `nature` : APPEL_OFFRE 21 014, ATTRIBUTION 7 425, RECTIFICATIF 1 387, PRE-INFORMATION 37, ANNULATION 37, MODIFICATION 31.
- Remarque : un rectificatif BOAMP est un **nouvel avis** avec son propre `idweb`, relié à l'avis initial par `annonce_lie` ou `ANNONCE_ANTERIEUR`.

### Bonus pour la phase 3
Les avis MAPA et FNS contiennent `urlProfilAcheteur` (par exemple `marches-publics.gouv.fr` pour PLACE). En agrégeant ce champ, on peut **construire automatiquement le registre des plateformes** et mesurer le volume par éditeur. Le choix des connecteurs de la phase 3 reposera ainsi sur des chiffres.

### Données personnelles
Les avis MAPA contiennent le nom, le téléphone et l'e-mail de l'agent référent (`correspondantPRM`). C'est à couvrir dans la mention RGPD.

## 2. TED

### Search API v3 (`POST https://api.ted.europa.eu/v3/notices/search`)
- Elle fonctionne **sans clé**. Le paramètre `fields` accepte **1 830 champs** (liste dans `tests/fixtures/ted/supported_fields_2026-11-28.json`), notamment : `procedure-identifier`, `notice-type`, `notice-version`, `contract-nature`, `classification-cpv`, `title-proc`/`title-lot`, `description-proc`/`description-lot`, `identifier-lot`, `estimated-value-*`, `deadline-receipt-tender-date-lot`, `buyer-name`, `organisation-identifier-buyer`, `place-of-performance-*`, `winner-*`, `result-value-*`, `change-*`, `modification-previous-notice-identifier`.
- Les valeurs sont multilingues (`{"fra": [...]}`) et souvent des listes **par lot, non nommées**. Exemple : `contract-nature: ["supplies","services","supplies","services"]`, impossible à rattacher à un lot précis sans le XML.
- **Volume France** (`buyer-country=FRA`) : 265 à 371 avis par jour, 6 502 sur novembre 2026. Une journée de l'UE entière représente environ 3 585 avis.
- **Pagination** : le mode `ITERATION` renvoie un `iterationNextToken` et supprime la limite des 15 000 résultats. Avec des requêtes par jour, on reste de toute façon très en dessous.
- Types d'avis observés (France, une journée) : `cn-standard` 185, `can-standard` 129, `can-desg`, `cn-social`, `can-modif`, `pin-only`, `pin-cfc-standard`, `pmc`, `veat`, `can-social`.

### XML d'origine
- **Le téléchargement d'un avis seul** (`https://ted.europa.eu/en/notice/<id>/xml`) répond `HTTP 202` avec `x-amzn-waf-action: challenge`, c'est-à-dire un challenge anti-robot AWS WAF. Le spec interdit de le contourner : **on ne l'utilise pas**.
- **Les paquets quotidiens** `https://ted.europa.eu/packages/daily/{AAAA}{NNNNN}` (année + numéro du JO S sur 5 chiffres, par exemple `202600231` pour le 27/11/2026) sont accessibles sans challenge. Chaque paquet est un tar.gz d'environ 18 Mo qui contient **tous les XML eForms de l'UE du jour** (3 585 fichiers, dont 335 pour la France).
- **Stratégie TED retenue** : (1) le paquet quotidien comme source brute principale (XML complet, rattachement exact des lots, stockage brut immuable conforme au spec) ; (2) la Search API pour l'incrémental intra-journalier, les contrôles de complétude (comptage par jour) et le backfill ciblé. Le numéro du JO S est calculé, puis vérifié par la présence du paquet.

## 3. Dédoublonnage BOAMP ↔ TED : constat clé
- Le champ BOAMP **`contractfolderid` est identique** au champ TED **`procedure-identifier`** (ContractFolderID eForms, un UUID). Vérification : le BOAMP 26-114930 et les avis TED 726082-2026 et 808962-2026 partagent l'UUID `f55c4e28-…`.
- Sur la journée du 27/11 : 267 procédures JOUE au BOAMP, 324 procédures françaises sur TED, et **les 267 se retrouvent sur TED** (100 %). TED compte environ 57 procédures françaises de plus (avis envoyés directement par d'autres eSenders, sans passer par le BOAMP).
- Les avis TED ne citent quasiment jamais l'`idweb` BOAMP (3 occurrences textuelles sur 335 avis).
- Conséquence : le dédoublonnage BOAMP ↔ TED se fait **à environ 100 % par identifiant exact**. L'appariement flou ne sert vraiment que pour les avis nationaux (FNS et MAPA, sans UUID) face aux profils d'acheteurs, et pour les DECP.

## 4. DECP
- Jeu « DECP consolidées (format tabulaire) » (`608c055b35eb4e6ee20eb325`, licence Etalab 2.0) : `decp.parquet` de 278 Mo, mis à jour chaque jour, avec un `schema.json` de 69 colonnes. On y trouve notamment `uid`, `id`, `acheteur_id`, `titulaire_id`, `montant`, `codeCPV`, `dureeMois`, `dateNotification`, `idAccordCadre`, `lieuExecution_code`, `montant_rationalise` et `montant_anomalie`.
- Ce jeu est publié par **une personne (« Colmo »)**, pas par une administration. Il est très bien retraité, mais c'est une dépendance à surveiller. Le jeu officiel du ministère de l'Économie (`5cd57bf6…`, fichiers JSON mensuels de 70 à 700 Mo) et les fichiers quotidiens de l'AIFE (`5df410e8…`) servent de solution de repli.
- Le même auteur publie aussi « Appels d'offres BOAMP et TED/JOUE au format tabulaire » (`deao.parquet`, 82 Mo, structure annoncée comme instable). Il est intéressant comme **référence de contrôle externe** pour mesurer notre couverture, pas comme source.

## 5. SIRENE
- `https://recherche-entreprises.api.gouv.fr/search?q=<siret>` répond sans clé et renvoie notamment `siren`, `nom_complet`, `nature_juridique`, `siege` et `activite_principale`. Il faudra respecter la limite de débit documentée (environ 7 requêtes par seconde) et mettre les résultats en cache dans `organizations`.

## 6. Limites rencontrées
- Depuis ce conteneur cloud, le proxy sortant coupe parfois les connexions (HTTP 000). Les connecteurs auront de toute façon des **reprises avec backoff exponentiel** et des requêtes idempotentes.
- L'export ODS est lent (environ 2 minutes par jour de données) : à réserver au backfill.
