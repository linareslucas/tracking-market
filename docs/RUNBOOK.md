# Runbook d'exploitation

Les commandes se lancent sur le VPS depuis `/opt/veille`, avec l'utilisateur `veille` :

```bash
cd /opt/veille && sudo -u veille bash
```

Pour ne pas retaper les deux fichiers compose :

```bash
alias dc='docker compose -f docker-compose.yml -f docker-compose.prod.yml'
```

## Un connecteur casse

Vous recevez un e-mail « [Veille] Alerte connecteur », ou le tableau de bord affiche une alerte.

1. **Lire l'erreur**, sur la page « Tableau de bord » ou avec :
   ```bash
   dc logs --since 24h worker | grep -E '"error"|failed' | tail -30
   ```
2. **Selon le type d'alerte** :
   - **« dernière exécution en échec »** : c'est souvent une panne passagère de la source (BOAMP, TED, data.gouv.fr). Relancez :
     ```bash
     dc exec worker veille run boamp
     ```
     (ou `ted`, ou `veille decp`). Si l'échec persiste plus d'une journée, la source a peut-être changé de format : passez à l'étape 3.
   - **« moins de 30 % du volume habituel »** : vérifiez d'abord sur le site de la source si elle a publié normalement (jour férié, maintenance). Si elle a publié et pas nous, son format a probablement changé.
3. **Erreurs de parsing en hausse** (taux de parsing sous 98 % dans `veille stats`) :
   ```bash
   dc exec api veille stats | head -20
   ```
   Les documents en erreur restent stockés en brut. Une fois le parseur corrigé et la nouvelle version installée, retraitez-les **sans rien re-télécharger** :
   ```bash
   dc exec worker veille reparse boamp --only-errors
   ```
4. Une fois réparé, rattrapez les jours manqués. Le curseur ne bouge pas, et cela ne crée pas de doublons :
   ```bash
   dc exec worker veille run boamp --backfill-days 7
   ```

## Le digest n'est pas arrivé

1. Le tableau de bord indique les envois des 14 derniers jours (« envoyé » ou « échec »).
2. En cas d'échec, c'est en général le SMTP (mot de passe changé, quota). Vérifiez les variables `VEILLE_SMTP_*` dans `.env`, redémarrez, puis testez avec :
   ```bash
   dc exec worker veille digest --user vous@agence-indivisible.fr
   ```
3. Un envoi en échec est retenté automatiquement à l'heure suivante.
4. Si le digest part mais arrive en spam : vérifiez les enregistrements SPF et DKIM du domaine (voir `docs/DEPLOY.md`).

## Les résumés IA ont disparu

- **Plafond quotidien atteint** : les avis restent listés, sans score. Le tableau de bord montre la consommation, et le plafond se règle avec `VEILLE_LLM_DAILY_BUDGET_USD`.
- **Clé absente ou invalide** : vérifiez `ANTHROPIC_API_KEY` dans `.env` et le crédit restant sur console.anthropic.com.
- **Relancer la qualification** :
  ```bash
  dc exec worker veille qualify
  ```

## Comptes utilisateurs

| Action | Commande |
|---|---|
| Créer un compte | `dc exec api veille users add prenom.nom@agence-indivisible.fr --name "Prénom Nom" --generate-password` (ajouter `--admin` pour un administrateur) |
| Réinitialiser un mot de passe | `dc exec api veille users passwd prenom.nom@agence-indivisible.fr --generate-password` (déconnecte toutes ses sessions) |
| Lister les comptes | `dc exec api veille users list` |

## Une fusion de doublons est fausse

Deux avis différents ont été regroupés dans la même procédure. Détachez l'avis fautif ; il ne sera plus jamais rattaché automatiquement à cette procédure :

```bash
dc exec api python -c "from sqlalchemy.orm import Session; from veille.db import get_engine; from veille.pipeline.dedup import unlink_notice; s=Session(get_engine()); unlink_notice(s, ID_AVIS, 'manual: raison'); s.commit()"
```

Puis lancez `dc exec worker veille dedup`. Une page d'administration remplacera cette commande.

## Disque plein

```bash
df -h
```

```bash
docker system prune
```

```bash
du -sh /var/backups/veille
```

Le stock brut des avis (volume `veille_raw_data`) grossit d'environ 2 Go par an. Il est copié hors site si `BACKUP_S3_REMOTE` est configuré.
