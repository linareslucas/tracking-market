# Installation sur le VPS

Cible : VPS OVH Debian ou Ubuntu (4 vCPU, 7,6 Go de RAM), domaine **tracking-market.agence-indivisible.fr**.

L'installation est faite par `deploy/install.sh`. Le script est idempotent : on peut le relancer sans risque. Il :
- installe Docker depuis le dépôt officiel ;
- crée l'utilisateur de service non root `veille` ;
- copie l'application dans `/opt/veille` et génère un `.env` avec un mot de passe PostgreSQL aléatoire ;
- configure le pare-feu (SSH, 80 et 443 uniquement), fail2ban et les mises à jour de sécurité automatiques ;
- installe les sauvegardes quotidiennes ;
- démarre la stack : PostgreSQL, API, worker et Caddy (HTTPS automatique).

> **En attendant la phase 2** (authentification intégrée à l'application), tout le site est protégé par un identifiant et un mot de passe uniques, générés à l'installation. Pour l'instant, le site expose seulement `/health` et `/api/connectors` : il n'y a pas encore d'interface.

## 1. Avant de commencer

1. **DNS** : créer un enregistrement `A` de `tracking-market.agence-indivisible.fr` vers `54.36.99.96`, puis vérifier :
   ```bash
   dig +short tracking-market.agence-indivisible.fr
   ```
   Caddy ne pourra obtenir le certificat HTTPS que lorsque cette commande renvoie l'IP du VPS.
2. **Port SSH** : si SSH n'écoute pas sur le port 22, définir `SSH_PORT` à l'étape suivante. Sinon, vous serez coupé par le pare-feu.
3. Avoir un accès root (ou sudo) au VPS.

## 2. Installation

Copier l'archive sur le VPS depuis votre poste :

```bash
scp tracking-market.zip root@54.36.99.96:/root/
```

Sur le VPS, décompresser :

```bash
apt-get install -y unzip && cd /root && unzip -o tracking-market.zip -d tracking-market
```

Lancer l'installation, en remplaçant l'e-mail. Il sert à Let's Encrypt pour les alertes sur le certificat :

```bash
cd /root/tracking-market && ACME_EMAIL=vous@agence-indivisible.fr ./deploy/install.sh
```

À la fin, le script affiche **l'identifiant (`equipe`) et le mot de passe** du site. Notez-les : le mot de passe n'est conservé que sous forme chiffrée. Pour choisir le mot de passe vous-même, ajoutez `BASIC_AUTH_PASSWORD=...` devant la commande.

Vérifier, en remplaçant le mot de passe :

```bash
curl -u equipe:MOT_DE_PASSE https://tracking-market.agence-indivisible.fr/health
```

La réponse attendue est `{"status":"ok"}`.

## 3. Commandes courantes

Toutes les commandes se lancent depuis `/opt/veille`, avec l'utilisateur `veille` :

```bash
cd /opt/veille && sudo -u veille bash
```

Pour éviter de répéter les deux fichiers compose :

```bash
alias dc='docker compose -f docker-compose.yml -f docker-compose.prod.yml'
```

| Action | Commande |
|---|---|
| État des services | `dc ps` |
| Logs du worker | `dc logs -f worker` |
| Indicateurs de qualité et de couverture | `dc exec api veille stats` |
| Lancer une collecte | `dc exec worker veille run boamp` |
| Redémarrer | `dc restart` |

## 4. Premier chargement : historique de 90 jours

Après l'installation, le worker collecte seul, mais seulement à partir des derniers jours. Pour charger l'historique (environ 1 h 15 au total, à lancer une seule fois) :

```bash
dc exec worker veille run boamp --backfill-days 90
```

```bash
dc exec worker veille run ted --backfill-days 90
```

```bash
dc exec worker veille dedup
```

```bash
dc exec worker veille awards
```

```bash
dc exec worker veille decp
```

```bash
dc exec worker veille sirene --limit 5000
```

Durées constatées en test : BOAMP 7 min, TED 7 min, dédoublonnage 35 min, DECP 5 min.

Ensuite, tout est automatique (heure de Paris) :
- BOAMP à 6 h 15, 13 h 15 et 19 h 15 ;
- TED à 10 h 30 et 15 h 30 du lundi au vendredi ;
- DECP à 7 h 45 ;
- après chaque collecte : dédoublonnage, attributions et SIRENE.

## 5. Mise à jour de l'application

Avec une nouvelle archive : la décompresser comme à l'étape 2, puis relancer `./deploy/install.sh`. Le `.env`, le mot de passe du site et les données sont conservés. Les migrations de base s'appliquent toutes seules au démarrage.

Si la note de version demande de réappliquer le filtre « services » (c'est le cas de la version du 30/11/2026) :

```bash
cd /opt/veille && sudo -u veille docker compose -f docker-compose.yml -f docker-compose.prod.yml exec worker veille rescope
```

### Notes de version

- **22/12/2026 — phase 2 : application web, digest, IA**
  1. Installer la mise à jour en précisant l'e-mail du premier administrateur. Le mot de passe unique provisoire disparaît : on se connecte désormais avec son compte.
     ```bash
     cd /root/tracking-market && ADMIN_EMAIL=vous@agence-indivisible.fr ADMIN_NAME="Prénom Nom" ./deploy/install.sh
     ```
     Le script affiche le mot de passe de ce compte : notez-le.
  2. Compléter `/opt/veille/.env`. Le script ne modifie pas un `.env` existant, il faut donc ajouter ces lignes à la main, puis redémarrer avec `dc up -d` :
     ```
     ANTHROPIC_API_KEY=sk-ant-...
     VEILLE_LLM_MODEL=claude-haiku-5-5
     VEILLE_LLM_DAILY_BUDGET_USD=1
     VEILLE_SMTP_HOST=ssl0.ovh.net
     VEILLE_SMTP_PORT=587
     VEILLE_SMTP_SECURITY=starttls
     VEILLE_SMTP_USER=veille@agence-indivisible.fr
     VEILLE_SMTP_PASSWORD=...
     VEILLE_MAIL_FROM=veille@agence-indivisible.fr
     ```
     Sans clé API, l'outil fonctionne sans scores IA. Sans SMTP, il n'envoie pas de digest.
  3. Réparer les caractères mal encodés à la source (« mise en ␦uvre » → « mise en œuvre »). Comptez une vingtaine de minutes :
     ```bash
     dc exec worker veille reparse boamp
     ```
     ```bash
     dc exec worker veille reparse ted
     ```
     ```bash
     dc exec worker veille dedup --recompute
     ```
  4. Créer les comptes de l'équipe (voir `docs/RUNBOOK.md`, « Comptes utilisateurs »), puis créer les recherches dans l'application.
  5. Tester l'envoi d'un digest, sans attendre 7 h :
     ```bash
     dc exec worker veille digest --user vous@agence-indivisible.fr
     ```

- **30/11/2026**
  - Les marchés de fournitures assortis de services secondaires (matériel + maintenance, par exemple) sont désormais exclus. Lancer `veille rescope` une fois après la mise à jour.
  - Une consultation relancée devient une procédure à part entière, liée à la première, qui passe au statut « relancée ». Si le premier marché a été attribué au moins 6 mois avant, le lien est typé « renouvellement ».

## 6. Sauvegardes

- **Chaque jour à 3 h 30** : dump PostgreSQL dans `/var/backups/veille`, vérifié puis conservé 30 jours. Journal : `/var/log/veille-backup.log`.
- **Copie hors site (recommandée)** : créer un conteneur OVH Object Storage (S3) et un utilisateur S3, puis renseigner dans `/opt/veille/.env` :
  ```
  BACKUP_S3_REMOTE=ovh:nom-du-conteneur
  RCLONE_CONFIG_OVH_ENDPOINT=https://s3.gra.io.cloud.ovh.net
  RCLONE_CONFIG_OVH_REGION=gra
  RCLONE_CONFIG_OVH_ACCESS_KEY_ID=...
  RCLONE_CONFIG_OVH_SECRET_ACCESS_KEY=...
  ```
  Les dumps y sont copiés (30 jours de rétention), ainsi que le stock brut des avis. Celui-ci est copié de façon incrémentale et n'est jamais purgé.
- **Sauvegarde manuelle** :
  ```bash
  ./deploy/backup.sh
  ```

### Restauration

Testée sur une base de 1,6 Go : dump de 189 Mo, restauration en 1 min 30.

```bash
./deploy/restore.sh /var/backups/veille/db-AAAAMMJJ-HHMMSS.dump
```

Pour récupérer d'abord un dump depuis le stockage objet :

```bash
docker run --rm --env-file .env -v /var/backups/veille:/backups rclone/rclone:1.68 copy "ovh:nom-du-conteneur/db/db-AAAAMMJJ-HHMMSS.dump" /backups
```

## 7. Ressources

Limites mémoire : PostgreSQL 2,5 Go, worker 2,5 Go, API 768 Mo, Caddy 256 Mo, soit environ 6 Go au maximum sur 7,6 Go. DuckDB, qui sert à l'import DECP, est plafonné à 1 Go (`VEILLE_DUCKDB_MEMORY_LIMIT`). Le VPS n'a pas de swap. Si besoin, en ajouter 2 Go par sécurité :

```bash
fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && echo '/swapfile none swap sw 0 0' >> /etc/fstab
```

## 8. En cas de problème

| Symptôme | Piste |
|---|---|
| Certificat HTTPS non obtenu | vérifier le DNS (`dig`), puis `dc logs caddy` |
| `dc exec api veille stats` montre un connecteur `failed` | `dc logs worker`, puis relancer avec `dc exec worker veille run <connecteur>` |
| Erreurs de parsing en hausse | la source a peut-être changé de format : `dc exec api veille stats`, voir `parse_error` dans `raw_documents` |
| Disque plein | `docker system prune` (images inutilisées), vérifier `/var/backups/veille` |
