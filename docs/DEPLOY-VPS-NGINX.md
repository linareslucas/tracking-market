# Deploying to the shared VPS (behind nginx)

For an agent or a person running **from a machine that has SSH access** (`ubuntu@54.36.99.96`,
key only). The VPS hosts other sites: nginx owns ports 80/443 and TLS (Certbot); this tool only
publishes `127.0.0.1:8088`. Also read the agency's `MISE-EN-LIGNE.md` (rules for the server).

Rules:
- **Do not run `deploy/install.sh` on this server**: it changes ufw, fail2ban and
  unattended-upgrades, which are already configured for every site.
- Do not restart or modify other containers or vhosts. Always `sudo nginx -t` before reloading.
- Never print or copy secrets from `.env` (only check that a key is present).
- Stop and ask the user if something differs from what is described below.

Compose: `name: veille` in `docker-compose.yml` makes the project name (and the volume
`veille_pg_data`) independent of the folder, so moving the folder keeps the data.

```bash
DC="sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.vps.yml"
```

## 1. Inspect (read only)

```bash
ssh -o BatchMode=yes ubuntu@54.36.99.96 'set -u
sudo cat /etc/nginx/sites-available/tracking-market* 2>/dev/null; echo ---
sudo docker ps --format "{{.Names}}\t{{.Status}}\t{{.Ports}}"; echo ---
ls -la /opt/; ls -la /opt/veille /opt/tracking-market 2>&1 | head -30; echo ---
sudo ss -ltnp | grep -E ":8088 |:5432 |:80 |:443 "; echo ---
sudo grep -rn "/opt/veille\|/opt/tracking-market" /etc/cron.d /etc/crontab /etc/systemd/system 2>/dev/null
sudo grep -o "^[A-Z_]*=" /opt/*/.env 2>/dev/null | sort -u'
```

Expected: a vhost proxying to `127.0.0.1:8088`, an existing install in `/opt/veille` with
containers `veille-*` (db, api, worker, caddy), and a backup cron at 03:30.

## 2. Back up the database

```bash
ssh ubuntu@54.36.99.96 'cd /opt/veille && sudo mkdir -p /var/backups/veille &&
sudo docker compose exec -T db pg_dump -U veille -Fc veille |
sudo tee /var/backups/veille/before-phase2-$(date +%Y%m%d-%H%M).dump >/dev/null &&
ls -la /var/backups/veille | tail -3'
```

## 3. Move the folder to `/opt/tracking-market` (the user's choice)

Only if `/opt/veille` exists and `/opt/tracking-market` does not:

```bash
ssh ubuntu@54.36.99.96 'set -euo pipefail
cd /opt/veille && sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml down
sudo mv /opt/veille /opt/tracking-market
# Point the backup cron (and anything found in step 1) at the new folder.
sudo grep -rl "/opt/veille" /etc/cron.d 2>/dev/null | xargs -r sudo sed -i "s#/opt/veille#/opt/tracking-market#g"
sudo grep -rn "/opt/tracking-market" /etc/cron.d'
```

`down` keeps volumes (never add `-v`).

## 4. Send the code

From the local clone, up to date with `origin/main`:

```bash
rsync -az --delete --exclude '.git' --exclude '.env' --exclude '.venv' --exclude 'data/' \
  --exclude 'web/node_modules' --exclude 'web/dist' --exclude '.DS_Store' \
  -e "ssh -o BatchMode=yes" ./ ubuntu@54.36.99.96:/tmp/tracking-market-deploy/

ssh ubuntu@54.36.99.96 'set -euo pipefail
sudo rsync -a --delete --exclude ".env" --exclude "data/" --exclude "deploy/auth.caddy" \
  /tmp/tracking-market-deploy/ /opt/tracking-market/
sudo rm -f /opt/tracking-market/deploy/auth.caddy
rm -rf /tmp/tracking-market-deploy'
```

## 5. Settings in `.env`

Check (names only) that `POSTGRES_PASSWORD` is present (the database URL is derived from it), then make sure
these lines exist (append the missing ones; do not change existing values):

```
VEILLE_ENV=prod
VEILLE_PUBLIC_URL=https://tracking-market.agence-indivisible.fr
VEILLE_LLM_MODEL=claude-haiku-5-5
VEILLE_LLM_DAILY_BUDGET_USD=1
```

`ANTHROPIC_API_KEY` and `VEILLE_SMTP_*` are entered by the user, never through the chat.

## 6. Build and start

```bash
ssh ubuntu@54.36.99.96 'set -euo pipefail; cd /opt/tracking-market
DC="sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.vps.yml"
$DC up -d --build --remove-orphans --wait
$DC ps
curl -s -o /dev/null -w "health %{http_code}\n" http://127.0.0.1:8088/health
curl -s -o /dev/null -w "app %{http_code}\n" http://127.0.0.1:8088/
curl -s -o /dev/null -w "api (expect 401) %{http_code}\n" http://127.0.0.1:8088/api/searches'
```

Migrations run automatically (service `migrate`). The build takes a few minutes (Node + Python).

## 7. nginx and HTTPS

The vhost must proxy everything to the container and pass the client address:

```nginx
location / {
    proxy_pass http://127.0.0.1:8088;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 120s;
}
```

Change only what is missing, then `sudo nginx -t && sudo systemctl reload nginx`. If there is
no certificate yet and `dig +short tracking-market.agence-indivisible.fr` returns `54.36.99.96`:

```bash
sudo certbot --nginx -d tracking-market.agence-indivisible.fr --redirect --non-interactive --agree-tos --keep-until-expiring
```

## 8. First administrator, data repair, checks

```bash
cd /opt/tracking-market && $DC exec api veille users list
$DC exec api veille users add EMAIL --name "Prénom Nom" --admin --generate-password
```

The password is printed once: give it to the user directly, do not store it.

Repair the characters mis-encoded at the source (about 20 min):

```bash
$DC exec -T worker veille reparse boamp && $DC exec -T worker veille reparse ted && $DC exec -T worker veille dedup --recompute
```

Finally open `https://tracking-market.agence-indivisible.fr/`: the login page must show
(a `200` alone does not prove the new version is served), then `/health`.
