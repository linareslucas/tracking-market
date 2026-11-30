# Phase 1 — Données officielles : compte rendu

Date : 29/11/2026. Données couvertes : 90 jours de publications (du 30/08 au 28/11/2026). Les chiffres viennent de `veille stats`.

## Critères d'acceptation

| Critère | Résultat |
|---|---|
| Backfill de 90 jours sans erreur bloquante | ✅ BOAMP : 29 964 avis (exactement le total annoncé par l'API). TED : 22 084 avis français. |
| Taux de parsing > 98 % par source | ✅ BOAMP **100 %** (0 erreur), TED **100 %** (0 erreur, 1 avis hors marchés publics ignoré). |
| Rapport de dédoublonnage sur un échantillon à valider | ✅ `docs/reports/dedup_sample_20261129.csv`, validé le 30/11/2026. |

## Couverture et complétude
- **TED** : nos comptes du jour sont **identiques** à ceux de l'API de recherche officielle (acheteur France) sur 5 dates de contrôle, par exemple 418/418 le 15/10. On y ajoute 0 à 2 avis par jour d'acheteurs étrangers dont le marché s'exécute en France.
- **BOAMP → TED** : 10 834 des 10 836 avis européens du BOAMP sont retrouvés sur TED (**99,98 %**). Les deux restants sont expliqués :
  - une attribution dont l'avis TED est antérieur à la fenêtre de 90 jours ;
  - l'ambassade de France à Budapest, que TED range avec la Hongrie.
- **Outre-mer** : Saint-Pierre-et-Miquelon, Saint-Barthélemy, Saint-Martin, Wallis-et-Futuna, la Polynésie et la Nouvelle-Calédonie ont leur propre code pays dans TED. Je les ai ajoutés au filtre France.

## Procédures (après dédoublonnage)

| Vu sur | Procédures |
|---|---|
| BOAMP + TED | 10 050 |
| BOAMP seul (MAPA, procédures formalisées nationales) | 5 144 |
| TED seul (avis envoyés à TED sans passer par le BOAMP) | 2 595 |
| **Total** | **17 789** |

Méthodes de rattachement :
- 12 488 par identifiant exact (UUID eForms commun au BOAMP et à TED) ;
- 492 par avis cité (rectificatifs nationaux vers l'avis initial) ;
- 78 par appariement flou (score moyen 0,92).

153 cas incertains sont dans la file « à vérifier ».

## Filtre « services » (audit)
- **Retenus** (30 847 avis) :
  - nature services : 30 070 ;
  - nature secondaire services : 319 ;
  - CPV des divisions 50 à 98 : 177 ;
  - nature inconnue (gardés par prudence, surtout des attributions MAPA) : 281.
- **Exclus** (21 201 avis, conservés en base avec leur motif) :
  - travaux : 9 785 ;
  - fournitures : 11 291 ;
  - mixte fournitures et travaux : 75 ;
  - CPV hors services : 50.

## Taux de remplissage (avis dans le périmètre)

| | Titre | Description | CPV | SIRET acheteur | Département | Date limite (appels) | Montant estimé |
|---|---|---|---|---|---|---|---|
| BOAMP | 100 % | 99,9 % | 91,3 % | 66,3 % | 99,7 % | 95,3 % | 36,1 % |
| TED | 100 % | 100 % | 100 % | 60,9 % | 87,1 % | 88,8 % | 41,3 % |

Ce qui manque est absent à la source :
- les MAPA n'ont ni CPV ni SIRET dans le BOAMP ;
- dans TED, l'identifiant de l'acheteur n'est pas toujours un SIRET ;
- les acheteurs déclarent rarement le montant estimé.

## DECP, attributions, SIRENE
- **DECP** : 832 672 lignes de marchés de services importées, sur 3,4 millions au total.
  - 95 456 marchés arrivent à échéance dans 6 à 18 mois (base de la vue « marchés à renouveler »).
  - 1 794 lignes sont déjà rattachées à une procédure des 90 derniers jours. Ce nombre augmentera, car les DECP sont publiées avec retard.
- **Attributions** : 20 733 lignes issues des avis d'attribution, plus 832 672 issues des DECP.
- **SIRENE** : 2 145 acheteurs enrichis jusqu'ici. Le job quotidien complète par lots de 2 000. Seuls des champs non personnels sont conservés (ni dirigeants ni élus).

## Problèmes trouvés et corrigés pendant le backfill
1. **Réponse JSON tronquée** malgré un HTTP 200 : le backfill BOAMP s'est arrêté. Ces réponses sont maintenant relancées avec un délai croissant.
2. **Avis TED hors marchés publics** (un avis d'enregistrement de société) : il est maintenant reconnu et ignoré.
3. **Collectivités d'outre-mer** absentes du filtre TED : corrigé, 5 avis récupérés.
4. **Relances de consultation** : deux appels d'offres du même acheteur, au même objet et à plus de 14 jours d'écart, étaient fusionnés automatiquement. Ils vont désormais dans la file « à vérifier ».
5. **Référentiels CSV non versionnés** : une règle `.gitignore` trop large les excluait. Corrigé, et la suite de tests passe sur un clone propre.

## Points d'attention
- Le dédoublonnage initial de 31 000 avis prend environ 35 minutes. En régime quotidien (environ 500 avis par jour), cela représente une vingtaine de secondes. Une optimisation reste possible si nécessaire.
- Le rattachement DECP → procédure repose sur le SIRET de l'acheteur, la similarité de l'objet et les dates (seuil 0,45). Il sera à calibrer quand on aura plus de recul.
- Pour l'instant, une relance n'est pas reliée à la procédure précédente. Faut-il les afficher comme liées dans la fiche procédure ?

## Décisions du 30/11/2026 (après validation)
- **Phase 1 acceptée.** Le dédoublonnage est validé et l'outil est installé sur le VPS.
- **Fournitures avec services secondaires** : exclues du périmètre. Le motif d'exclusion est `<nature>_with_additional_services`. Cela concerne 319 avis sur 90 jours.
- **Relances** : une consultation relancée devient une procédure à part entière, liée à la première (`procedure_relations`). La première passe au statut « relancée » et sa version est incrémentée, ce qui alimentera la section « Suivi » du digest. Un nouvel appel lancé au moins 6 mois après une attribution est typé « renouvellement ». Sur 90 jours : 9 relances détectées.
