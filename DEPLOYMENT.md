# Paperstack VPS Deployment Guide

This guide deploys Paperstack at:

```text
https://paperstack.nazhif.dev
```

Recommended production shape:

- PostgreSQL with pgvector as a Compose service (`db`) on the same VPS, dumped nightly and before every deploy (see [Backups](#16-backups)).
- Docker Compose for the Paperstack frontend and backend.
- Host Nginx as the public reverse proxy.
- Certbot for Let's Encrypt TLS.
- GitHub remains the source of truth.

Containerizing is the better default for this VPS because you plan to run other projects on it. Each project can own its dependencies, ports, env files, and deploy cycle without polluting the host Python/Node environment.

## 1. Local Prerequisites

You need these on your local machine:

```text
SSH client
Git access to the Paperstack GitHub repository
Your VPS public IP address
Your domain DNS dashboard
```

Confirm you can SSH into the VPS. Most VPS providers start with `root` access:

```bash
ssh root@<your-vps-ip>
```

If your provider gives you a non-root user instead, use that user in the first SSH command.

## 2. DNS

Create a DNS record for Paperstack:

```text
Type: A
Name: paperstack
Value: <your-vps-ipv4>
TTL: Auto or 300
```

If your VPS has IPv6, add this too:

```text
Type: AAAA
Name: paperstack
Value: <your-vps-ipv6>
TTL: Auto or 300
```

Verify DNS from your local machine:

```bash
dig paperstack.nazhif.dev
```

Continue once it resolves to your VPS.

## 3. First VPS Login And User Setup

SSH into the VPS:

```bash
ssh root@<your-vps-ip>
```

Create a deploy user:

```bash
adduser deploy
usermod -aG sudo deploy
```

Copy your SSH key to the deploy user. From your local machine, run:

```bash
ssh-copy-id deploy@<your-vps-ip>
```

Test the deploy user login:

```bash
ssh deploy@<your-vps-ip>
```

Optional hardening after deploy-user SSH works:

```bash
sudo nano /etc/ssh/sshd_config
```

Recommended SSH settings:

```text
PermitRootLogin no
PasswordAuthentication no
PubkeyAuthentication yes
```

Restart SSH after editing:

```bash
sudo systemctl restart ssh
```

Keep one existing SSH session open while testing a new login, so you do not lock yourself out.

## 4. Install Server Packages

SSH as `deploy`:

```bash
ssh deploy@<your-vps-ip>
```

Update packages:

```bash
sudo apt update
sudo apt upgrade -y
```

Install base tools:

```bash
sudo apt install -y ca-certificates curl git gnupg nginx certbot python3-certbot-nginx ufw
```

Install Docker from Docker's official apt repository:

```bash
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
printf '%s\n' "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && printf '%s' "${UBUNTU_CODENAME:-$VERSION_CODENAME}") stable" | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

Allow the deploy user to run Docker:

```bash
sudo usermod -aG docker deploy
```

Log out and back in so the Docker group applies:

```bash
exit
ssh deploy@<your-vps-ip>
```

Verify Docker:

```bash
docker --version
docker compose version
docker run --rm hello-world
```

Configure firewall:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw enable
sudo ufw status
```

## 5. Clone Paperstack

Create the app directory:

```bash
sudo mkdir -p /opt/paperstack
sudo chown deploy:deploy /opt/paperstack
```

If the GitHub repo is public, clone with HTTPS:

```bash
git clone https://github.com/<your-github-user>/<your-repo>.git /opt/paperstack
```

If the GitHub repo is private, create a deploy key on the VPS:

```bash
ssh-keygen -t ed25519 -C "paperstack-vps" -f ~/.ssh/paperstack_deploy
cat ~/.ssh/paperstack_deploy.pub
```

Add the printed public key to GitHub:

```text
Repository > Settings > Deploy keys > Add deploy key
Title: paperstack-vps
Allow write access: disabled
```

Add SSH config on the VPS:

```bash
nano ~/.ssh/config
```

Use:

```sshconfig
Host github.com-paperstack
    HostName github.com
    User git
    IdentityFile ~/.ssh/paperstack_deploy
    IdentitiesOnly yes
```

Clone with the deploy key:

```bash
git clone git@github.com-paperstack:<your-github-user>/<your-repo>.git /opt/paperstack
```

Replace `<your-github-user>/<your-repo>` with the real GitHub repository path.

## 6. Production Environment File

Create the backend env file on the VPS:

```bash
nano /opt/paperstack/packages/backend/.env
```

Use production values:

```env
POSTGRES_USER=paperstack
POSTGRES_PASSWORD=...
POSTGRES_DB=paperstack
DATABASE_URL=postgresql+asyncpg://paperstack:<POSTGRES_PASSWORD>@db:5432/paperstack

GITHUB_CLIENT_ID=...
GITHUB_CLIENT_SECRET=...
GOOGLE_CLIENT_ID=...
GOOGLE_CLIENT_SECRET=...

JWT_SECRET=...
JWT_ALGORITHM=HS256
JWT_ACCESS_EXPIRE_MINUTES=30
JWT_REFRESH_EXPIRE_DAYS=30

FRONTEND_URL=https://paperstack.nazhif.dev
BACKEND_URL=https://paperstack.nazhif.dev
ENCRYPTION_KEY=...

OPENCODE_API_KEY=...
# Optional: Claude-served Paper* models (see the note below)
ANTHROPIC_API_KEY=...

ADMIN_EMAILS=you@example.com
```

Important env notes:

- Do not set `DEV_DATABASE_URL` in production. The app prefers `DEV_DATABASE_URL` over `DATABASE_URL` when it exists.
- Keep `JWT_SECRET` stable unless you intentionally want to invalidate existing sessions.
- Keep `ENCRYPTION_KEY` stable. Rotating it breaks encrypted OAuth/API tokens unless you migrate them.
- Keep `packages/backend/.env` only on the VPS. Do not commit it.
- `ADMIN_EMAILS` is the **only** way the first admin is created. Set it before the first login after deploying the admin console, or `/admin` is unreachable and there is no in-app recovery — see [Admin console access](#admin-console-access) below.
- `OPENCODE_API_KEY` (OpenCode Go plan) serves our own models and all embeddings. Without it, no paper can be indexed and every request on our models fails with 402. The Go plan has a monthly limit for each model, the embedding model included, so check its usage in the OpenCode console now and then. The app no longer uses OpenRouter: `OPENROUTER_API_KEY` and everything that starts with `OPENROUTER_`, `RERANKER_` or `COLLECTION_RERANK_` can go from this file. If `OPENCODE_FALLBACK_MODEL` is set, it has to be a model that the Go plan still has (`deepseek-v4-flash` is gone) and that none of the Paper models uses.
- `ANTHROPIC_API_KEY` serves any app-key catalog row whose provider is `anthropic`, which is how PaperFast and PaperSmart run on Claude, paid for by the Max plan's monthly API credits. It is optional. Without it, every Claude row silently falls back to its OpenCode `fallback_model`, so it is safe to deploy the code before the key exists. **The spend ceiling lives in the Anthropic Console, not in this app.** Create the key in a dedicated workspace with a monthly spend limit, and leave auto-reload off and buy no credits. When the pool or the limit runs out, Claude starts refusing calls and the app falls back to OpenCode on its own. A healthy fallback logs `Leaving Claude … credit pool exhausted` at WARNING. An ERROR-level `Leaving Claude` line means a request bug, not weather. Before moving a row onto Claude in `/admin`, run `PYTHONPATH=. python scripts/smoke_tool_calling.py --provider anthropic --model claude-haiku-5-5 --model claude-sonnet-5-5` in the api container. It calls Claude without the fallback, so a broken path fails there instead of hiding behind OpenCode.
- The `db` container reads `POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` from this same file, so it stays the one secret to back up. Postgres applies them only when its data volume is first created; changing `POSTGRES_PASSWORD` later does not change the real password, so if you rotate it, run `ALTER ROLE` in the database as well. `DATABASE_URL` must carry the same password, the host `db` and no SSL parameter: the connection never leaves the Compose network. Use `openssl rand -hex 24` for the password, since hex needs no URL escaping. Because `db` reads this file too, any edit to it changes `db`'s config, and the next `up -d` or `up -d api` restarts Postgres along with the api (a few seconds; the data volume is untouched). To pick up an edit without that, use `up -d --no-deps --force-recreate api worker`: both read this file.

Generate secrets on the VPS if needed:

```bash
openssl rand -hex 32
openssl rand -hex 32
```

## 7. Google OAuth For Public Login

In Google Cloud Console, configure the OAuth client:

```text
Authorized JavaScript origins:
https://paperstack.nazhif.dev
http://localhost:5173

Authorized redirect URIs:
https://paperstack.nazhif.dev/v1/auth/google/callback
http://localhost:8000/v1/auth/google/callback

Authorized domain:
nazhif.dev
```

To allow non-testers:

1. Open Google Cloud Console.
2. Go to **APIs & Services** > **OAuth consent screen**.
3. Use `External` user type for normal Google accounts.
4. Complete app name, support email, developer contact email, and authorized domain `nazhif.dev`.
5. Add only the scopes the app uses.
6. Publish the OAuth app so its status is **In production**.

Scopes used by this project:

```text
openid
email
profile
https://www.googleapis.com/auth/drive.file
```

After publishing, users no longer need to be listed as test users.

Google may still show an unverified-app warning or request app verification. If verification is required, prepare:

- Public homepage: `https://paperstack.nazhif.dev`
- Privacy policy URL
- Terms of service URL, if applicable
- Explanation that Paperstack uses Google Drive only for files the user chooses or creates through the app
- Demo video, if Google requests one

### Sign-in for the new app

Off until `APP_URL` is set. The new app has its own address (see [The new app](#the-new-app)) and asks for less, so it needs its own setup:

1. **GitHub:** under **Settings > Developer settings > OAuth Apps**, create a second app with the callback `https://<new address>/v2/auth/github/callback`. Don't change the existing one: the current site and the papers in GitHub repos need it.
2. **Google:** add `https://<new address>/v2/auth/google/callback` to the redirect URIs of the existing client.
3. Add to `packages/backend/.env`, then recreate `api` and `worker` as in [Paper storage](#paper-storage):

```env
APP_URL=https://<new address>
GITHUB_LOGIN_CLIENT_ID=...
GITHUB_LOGIN_CLIENT_SECRET=...
# Who may sign in, with commas between the addresses, or * for everyone.
# ADMIN_EMAILS always may.
APP_ALLOWED_EMAILS=first@example.com,second@example.com
```

## 8. Production Compose Files

This repo includes production Docker files:

```text
docker-compose.prod.yml
packages/backend/Dockerfile
packages/frontend/Dockerfile
packages/frontend/nginx.conf
packages/web/Dockerfile
packages/web/nginx.conf
.dockerignore
```

The Compose file exposes containers only on localhost:

```text
Frontend container: 127.0.0.1:3001 -> container port 80
New app container:  127.0.0.1:3011 -> container port 8080
Backend container:  127.0.0.1:8001 -> container port 8000
Database container: no host port; reachable only as `db` from this project's containers
Worker container:   no port; it takes its work from the database
```

To open a SQL shell, exec into the container: `docker compose -f docker-compose.prod.yml exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`. The database lives in the `paperstack_postgres-data` Docker volume. **Never run `docker compose down -v`** or prune volumes on this box: deleting that volume deletes the production database.

That pattern works well for multiple projects on one VPS. Each project gets its own localhost ports, and host Nginx routes public domains to the right project.

## 9. Build And Start Containers

Go to the repo:

```bash
cd /opt/paperstack
```

Build images:

```bash
docker compose -f docker-compose.prod.yml build
```

Run database migrations:

```bash
docker compose -f docker-compose.prod.yml run --rm api uv run alembic upgrade head
```

`run` starts the `db` service first and waits for it to report healthy. On a fresh volume this creates the whole schema in an empty database; if you are rebuilding the box with existing data, restore the latest dump first (see [Restore](#restore)) and then run this. The command is safe to re-run when the database is already at the latest migration; Alembic will report that there is nothing new to apply.

Start the app:

```bash
docker compose -f docker-compose.prod.yml up -d
```

Check containers:

```bash
docker compose -f docker-compose.prod.yml ps
```

Optional Compose syntax check without printing env secrets:

```bash
PAPERSTACK_ENV_FILE=/dev/null docker compose -f docker-compose.prod.yml config
```

Do not paste normal `docker compose config` output publicly, because Compose expands `env_file` values.

Check logs:

```bash
docker compose -f docker-compose.prod.yml logs -f api
docker compose -f docker-compose.prod.yml logs -f worker
docker compose -f docker-compose.prod.yml logs -f web
docker compose -f docker-compose.prod.yml logs -f app
```

Test the backend locally on the VPS:

```bash
curl http://127.0.0.1:8001/health
```

Expected response:

```json
{"status":"ok","version":"0.1.0"}
```

## 10. Configure Host Nginx

Create the Nginx site:

```bash
sudo nano /etc/nginx/sites-available/paperstack
```

Use this config:

```nginx
server {
    listen 80;
    listen [::]:80;
    server_name paperstack.nazhif.dev;

    client_max_body_size 50M;

    location /v1/ {
        proxy_pass http://127.0.0.1:8001;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_buffering off;
        proxy_read_timeout 300s;
    }

    location /health {
        proxy_pass http://127.0.0.1:8001;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location / {
        proxy_pass http://127.0.0.1:3001;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Enable the site:

```bash
sudo ln -s /etc/nginx/sites-available/paperstack /etc/nginx/sites-enabled/paperstack
sudo nginx -t
sudo systemctl reload nginx
```

If `/etc/nginx/sites-enabled/default` still catches the domain, remove the default site:

```bash
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl reload nginx
```

## 11. Enable HTTPS

Run Certbot:

```bash
sudo certbot --nginx -d paperstack.nazhif.dev
```

Choose the redirect-to-HTTPS option when prompted.

Verify renewal:

```bash
sudo certbot renew --dry-run
```

### Before everyone may sign in

The api doesn't start with `APP_ALLOWED_EMAILS=*` until this is done, because the new app's privacy page (`/privacy`) would be wrong:

1. **Read `/privacy` and `/terms` as the person responsible.** They are a draft, written from what the code does. They are not legal advice. Depending on where you live, you may need more, for example an imprint.
2. **Say who you are**, in `packages/backend/.env`:

```env
OPERATOR_NAME=...
# Better an address just for this than your own: everyone can see it.
CONTACT_EMAIL=...
# A sentence, shown as it is.
HOSTING=The server is at <company> in <country>, and the papers are at Cloudflare.
```

3. **Leave `TRAINING_DATA_LOGGING_ENABLED` out**, or set it to `false`. The page says that nothing is collected for training.
4. **Check what the page promises about the server:**
   - Nginx's logs are deleted after 14 days: `grep -A8 'nginx/\*.log' /etc/logrotate.d/nginx` has to say `daily` and `rotate 14`, which is Ubuntu's default.
   - Backups are deleted after 90 days at most, wherever they are.
5. **Check what it promises about the models.** In OpenCode, under **Settings > Privacy**, models that train on requests have to stay blocked. Before you point a Paper model at another one in `/admin/models`, look up how long that one keeps requests.

### The new app

Until the switch, the new app runs beside the current site at an address of its own, here `beta.paperstack.nazhif.dev`. Both use the same api and database, so an account has the same papers in both.

1. **DNS:** add an `A` record for `beta.paperstack` that points to the VPS, as in [DNS](#2-dns).
2. **Nginx:** create `/etc/nginx/sites-available/paperstack-beta` with the config below. The api has to answer at the same address as the app, because the session cookie depends on it.

```nginx
server {
    listen 80;
    listen [::]:80;
    server_name beta.paperstack.nazhif.dev;

    # A PDF can be 50 MB, and the request around it is a little larger.
    client_max_body_size 52M;

    # Search engines should only know the real address.
    add_header X-Robots-Tag "noindex" always;

    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;

    location ~ ^/v[12]/ {
        proxy_pass http://127.0.0.1:8001;
        proxy_buffering off;
        proxy_read_timeout 300s;
    }

    location / {
        proxy_pass http://127.0.0.1:3011;
    }
}
```

3. **Enable it, with HTTPS.** Without HTTPS nobody can sign in, because browsers refuse the session cookie:

```bash
sudo ln -s /etc/nginx/sites-available/paperstack-beta /etc/nginx/sites-enabled/paperstack-beta
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d beta.paperstack.nazhif.dev
```

4. **Sign-in:** follow [Sign-in for the new app](#sign-in-for-the-new-app), with `APP_URL=https://beta.paperstack.nazhif.dev`.

The app's own container sets the content security policy and the other safety headers, in `packages/web/nginx.conf`. To see that they arrive: `curl -sI https://beta.paperstack.nazhif.dev/`.

### The switch

After this, `paperstack.nazhif.dev` shows the new app to everyone. It takes a few minutes, changes no data, and can be undone.

**Only when all of this is true:**

- [Before everyone may sign in](#before-everyone-may-sign-in) is done. Everyone who has an account must be able to sign in, so `APP_ALLOWED_EMAILS` becomes `*`.
- In `/admin/files`, "Only at GitHub or Google" is 0, or you know why for each reason in the list. Papers that aren't copied still open.
- `/admin/jobs` shows no failed jobs that you can't explain.
- You have restored a dump from the off-box copy once, on another machine ([Restore](#restore)).
- People have used the beta for at least a week, and nothing got lost.
- The current site has been deployed with `Cache-Control: no-cache` for a few days: `curl -sI https://paperstack.nazhif.dev/ | grep -i cache-control`. Otherwise some browsers keep showing its old start page.

**The steps:**

1. Take a dump: `scripts/backup-db.sh before-switch`.
2. **Google:** add `https://paperstack.nazhif.dev/v2/auth/google/callback` to the redirect URIs, and leave the others.
3. **Settings:** in `packages/backend/.env`, set `APP_URL=https://paperstack.nazhif.dev` and `APP_ALLOWED_EMAILS=*`. Leave `FRONTEND_URL` as it is. Then:

```bash
docker compose -f docker-compose.prod.yml up -d --no-deps --force-recreate api worker
curl -s https://paperstack.nazhif.dev/health
```

4. **GitHub:** in the app that the new sign-in uses, change the callback to `https://paperstack.nazhif.dev/v2/auth/github/callback`. It can only have one. Leave the older app as it is.
5. **Nginx:** keep a copy of both files, then change them. Leave the lines that Certbot added.

```bash
cd /etc/nginx/sites-available
sudo cp paperstack ~/nginx-paperstack.before-switch
sudo cp paperstack-beta ~/nginx-paperstack-beta.before-switch
```

In `paperstack`, set `client_max_body_size 52M;`, replace `location /v1/ {` with `location ~ ^/v[12]/ {`, and in `location /` replace port `3001` with `3011`. `location /health` has to stay, because every deploy checks it.

In `paperstack-beta`, in the block that listens on 443, replace all `location` blocks with this one. It is a 302 because browsers remember a 301, and then you couldn't undo it:

```nginx
    location / {
        return 302 https://paperstack.nazhif.dev$request_uri;
    }
```

```bash
sudo nginx -t && sudo systemctl reload nginx
```

6. **Look:** open `https://paperstack.nazhif.dev/library` in a private window. You should land on the login page of the new app. Sign in with GitHub, sign out, sign in with Google. Open a paper, ask something, add a paper. Open an old link such as `/viewer/<paper id>`.

Everyone has to sign in once more. Links to papers and collections from before keep working, also when someone has to sign in first.

**To undo it:** put the two Nginx files back and reload Nginx. In `.env`, set `APP_URL` and `APP_ALLOWED_EMAILS` back and recreate `api` and `worker`. Change the callback at GitHub back. Papers, highlights and chats from the time in between are in both, because they share the database. People have to sign in again.

**Papers that are still at GitHub or Google.** The new sign-in doesn't renew the access to them. If someone's papers can't be copied because "the login doesn't work any more", send that person this address, which does renew it and ends in the new app: `https://paperstack.nazhif.dev/v1/auth/github/login`, or `.../v1/auth/google/login`.

Keep the current site's container (`web`) running until the clean-up, which comes at least 30 days later.

## 12. Smoke Test Production

Check health from your local machine:

```bash
curl https://paperstack.nazhif.dev/health
```

Open the app:

```text
https://paperstack.nazhif.dev
```

Test login:

```text
https://paperstack.nazhif.dev/login
```

Expected OAuth callback shape:

```text
https://paperstack.nazhif.dev/auth/callback#access_token=...
```

The frontend should then navigate to `/library`.

## 13. Automated Deploys From GitHub

The workflow in `.github/workflows/ci-cd.yml` runs these checks for pull requests
targeting `main` and for pushes to `main`:

```text
Backend Ruff lint and format checks
Backend type checks and import rules
Backend pytest suite
Alembic migration chain against pgvector PostgreSQL
API schema and generated API client are up to date
ESLint, Vitest and production build of the current site
ESLint, Vitest and production build of the new app
Production Docker image builds
```

After all checks pass on a push to `main`, GitHub Actions connects to the VPS,
checks out the exact commit that passed CI, pulls the images CI built for it, applies
Alembic migrations, starts the containers, and checks both the private and public
health endpoints. Deployments are serialized so two releases cannot modify
production at the same time. After the internal health check passes, superseded
Docker images carrying Paperstack's project label are pruned without affecting
images from other VPS applications.

The workflow applies migrations automatically but never downgrades them. Just before it migrates, it dumps the database with `scripts/backup-db.sh pre-deploy`, and a failed dump stops the deploy before anything changes. A migration failure stops the deployment before the new containers replace the running application, but a successful migration is not rolled back if a later health check fails: restore the `paperstack-pre-deploy-*` dump (see [Restore](#restore)) if you need the old schema back.

### Where the images come from

CI builds the images `paperstack-api`, `paperstack-web` (the current site) and `paperstack-app` (the new app) and, on a push to `main`, uploads them to GitHub's registry, tagged with the commit, for example `ghcr.io/nazhifkojaz/paperstack-api:<commit>`. The deploy job then runs `scripts/fetch-images.sh` on the VPS, which pulls the three and names them `paperstack-api:latest` and so on, the names Compose runs. If the pull fails, the script builds the images on the VPS instead and the deploy log shows a warning. The set that was running before is kept as `:previous` for [Rollback](#15-rollback).

The registry packages are private, and nothing needs setting up: the workflow uses its own `GITHUB_TOKEN`, which expires when the job ends and is never saved on the VPS. Keep the packages private: older API images contain `pymupdf-layout`, whose licence allows only non-commercial use. Newer ones don't.

### The worker

The `worker` container runs everything slow: indexing, summaries, insights, graphs and highlights. The api writes a job to the `pgqueuer` table in the same transaction as the change that needs it, and the worker picks it up. It uses the `paperstack-api` image, so there is nothing extra to build or roll back.

- **Deploys:** the old worker stops taking jobs, finishes the ones it is running for up to 2 minutes, and then the new one starts. A job that was cut off is started again about a minute later. The one exception is an auto-highlight analysis: its finished parts are already charged, so it is marked as interrupted and the user runs it again.
- **Memory:** each PDF is read in a process of its own, one at a time, and the container is capped at 1.2 GB. A PDF that needs more fails with "too large or complex to read", and nothing else is affected.
- **Failed jobs:** a job that keeps failing for a reason of its own (not a bad PDF or a refused model, which are shown to the user) stays in the table with status `failed`. The new app lists them under `/admin/jobs`, says why they failed, and can start them again.

### Paper storage

Papers can be stored in a private bucket of ours instead of each user's GitHub repo or Google Drive. It is off until all four `FILES_*` variables are set. From then on, new papers go to the bucket; older ones stay where they are and keep working. These steps are for Cloudflare R2:

1. In the Cloudflare dashboard, open **R2 object storage** and create a bucket, for example `paperstack-papers`. Leave public access off (no `r2.dev` address, no custom domain): the api checks who is asking and passes the file on.
2. Under **Account Details**, choose **Manage** next to **API Tokens** and create an **Account API token** with the permission **Object Read & Write**, for this bucket only. The secret is shown once.
3. Add this to `packages/backend/.env` on the VPS:

```env
FILES_ENDPOINT_URL=https://<account id>.r2.cloudflarestorage.com
FILES_BUCKET=paperstack-papers
FILES_ACCESS_KEY_ID=...
FILES_SECRET_ACCESS_KEY=...
```

4. Restart both services that use it: `docker compose -f docker-compose.prod.yml up -d --no-deps --force-recreate api worker`. With only some of the four set, they refuse to start and say so.
5. Upload a paper, open it, and delete it. The object `u/<user id>/<paper id>.pdf` appears in the bucket and is gone again a few seconds after the deletion.

**Copying the older papers.** Tell your users first. Then open **Files** in `/admin` and start with **Copy only mine**; if those papers open, continue with **Copy everyone's**. The worker copies two papers at a time, only reads from GitHub and Google Drive, and checks every file against its checksum. **Stop** ends it after the papers in progress, and starting again goes on where it stopped. The page counts what couldn't be copied and why; most often an owner has to sign in again first.

A bucket created in a jurisdiction has its own address, for example `https://<account id>.eu.r2.cloudflarestorage.com`. **Don't remove these variables once papers are stored there:** those papers could no longer be opened. If the storage can't be reached, opening a paper answers 502 and everything else keeps working.

### GitHub production environment

Create an environment named `production` under:

```text
Repository > Settings > Environments > New environment
```

Restrict the environment's deployment branches to `main`. Leave required
reviewers disabled for the fully automatic deployment selected for this project.

Add these environment secrets:

| Secret | Value |
| --- | --- |
| `VPS_HOST` | VPS hostname or IP address |
| `VPS_USER` | `deploy` |
| `VPS_SSH_PRIVATE_KEY` | Private half of a dedicated GitHub Actions SSH key |
| `VPS_SSH_KNOWN_HOSTS` | Verified SSH host-key line for the VPS |

If SSH does not use port 22, add an environment variable named `VPS_PORT` with
the correct port. Repository-level secrets and variables with the same names also
work, but environment-level values keep production access scoped to the
`production` deployment job.

Create a dedicated CI deployment key on a trusted machine:

```bash
ssh-keygen -t ed25519 -C "paperstack-github-actions" -f paperstack_github_actions
ssh-copy-id -i paperstack_github_actions.pub deploy@<your-vps-ip>
```

Store the contents of `paperstack_github_actions` as
`VPS_SSH_PRIVATE_KEY`. Do not commit either key. Obtain the VPS host key and
verify its fingerprint against the key shown by the VPS provider or the server's
`/etc/ssh/ssh_host_ed25519_key.pub` before storing the `known_hosts` line:

```bash
ssh-keyscan -H <your-vps-ip>
```

The VPS still needs its existing read-only GitHub deploy key because the deploy
job runs `git fetch` inside `/opt/paperstack`.

### Protect main

Create a branch protection rule or ruleset for `main` under:

```text
Repository > Settings > Rules > Rulesets
```

Require pull requests and require the `CI passed` status check. Also block force
pushes and branch deletion. GitHub Actions reports `CI passed` only after every
backend, frontend, and production-image job succeeds.

### Manual deploy

SSH into the VPS:

```bash
ssh deploy@<your-vps-ip>
```

Deploy the latest GitHub version:

```bash
cd /opt/paperstack
git switch main
git pull --ff-only origin main
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml run --rm api uv run alembic upgrade head
docker compose -f docker-compose.prod.yml up -d
docker image prune -f --filter "label=dev.nazhif.paperstack.managed=true"
```

Check status and logs:

```bash
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs --tail=100 api
sudo nginx -t
```

## 14. Deploying the Latest Major Update

This release includes onboarding UX improvements, contextual retrieval, auto-highlight resilience changes, and a new training-data logging schema. It also switches the embedding model from 2048-dim Nemotron vectors to 1024-dim Qwen3-Embedding-8B vectors.

### Pre-deploy backup

Before deploying this update, take a dump. The embedding migration truncates the `pdf_chunks` table and resets PDF index status, so existing PDFs must be re-indexed lazily on next access.

```bash
cd /opt/paperstack
bash scripts/backup-db.sh pre-update
```

### Pull and build

```bash
cd /opt/paperstack
git switch main
git pull --ff-only origin main
docker compose -f docker-compose.prod.yml build --no-cache
```

Use `--no-cache` so the frontend build picks up the new `VITE_API_URL=/v1` arg and the backend installs any updated Python dependencies.

### Run migrations

```bash
docker compose -f docker-compose.prod.yml run --rm api uv run alembic upgrade head
```

The migration `d9e2f3a8b1c4` will:

- Truncate `pdf_chunks`.
- Reset `pdf_index_status` to `not_indexed`.
- Recreate the embedding column as `halfvec(1024)`.

Migration `e2a4c6f8b0d1` will create the new `training_data` schema and tables.

If the migration fails, do not start the app. Restore from backup and investigate.

### Review new environment variables

Open `/opt/paperstack/packages/backend/.env` and add or review these optional variables introduced or relevant in this release:

```env
# Contextual retrieval (default True)
CONTEXTUAL_RETRIEVAL_ENABLED=true

# Training-data logging (default False, opt-in)
TRAINING_DATA_LOGGING_ENABLED=false
TRAINING_DATA_DEFAULT_ELIGIBLE=false
TRAINING_DATA_CONSENT_VERSION=

# Auto-highlight resilience
AUTO_HIGHLIGHT_THOROUGH_CONCURRENCY=2
RATE_LIMIT_AUTO_HIGHLIGHT_ANALYZE=20/minute

# Admin console bootstrap — REQUIRED before the first login after deploying
# the admin console. Comma-separated. See "Admin console access" below.
ADMIN_EMAILS=you@example.com

# Daily credit budget per tier, in whole credits. These are the code-level
# fallback; once you set limits in the admin console (Tiers) the database
# value wins and these stop mattering. One credit buys 1,000 weighted tokens,
# where the weight is the model's credit_multiplier, so the same budget goes
# three times further on PaperFast than on PaperSmart. -1 is unlimited.
# Replaces the five per-feature QUOTA_PAID_*_DAILY counters, which no longer
# exist — leaving them set does nothing, silently.
QUOTA_CREDITS_DAILY=200
QUOTA_PAID_CREDITS_DAILY=2000

# What one LLM call costs when the provider returns no usage block.
DEFAULT_UNREPORTED_CALL_TOKENS=1000

# Rate limits on the routes that spend credits (chat stream, explain,
# paraphrase, summary; auto-highlight analyze has its own). Keyed by IP.
RATE_LIMIT_AI_GENERATION=20/minute

# Admin API rate limit (default 120/minute)
RATE_LIMIT_ADMIN=120/minute
```

### Admin console access

The console at `/admin` lets an admin change the model catalog, per-tier daily
quotas, user tiers, and a curated set of runtime tuning values **without a
redeploy**. Changes apply on the next request.

Two user columns back this, and they are deliberately independent:

| Column | Values | Controls |
| ------ | ------ | -------- |
| `role` | `user` \| `admin` | Access to `/admin` |
| `tier` | `free` \| `paid` | Daily in-house quotas and which models are selectable |

Keeping them separate means an admin can sit on the **free** tier and reproduce
exactly what a free user sees — the most useful thing a dev account can do.

**Creating the first admin.** There is no bootstrap UI and no CLI. A user is
promoted to `admin` when their *provider-verified* email matches an entry in
`ADMIN_EMAILS`, checked on **every** login:

```bash
# On the VPS, before the first post-deploy login
nano /opt/paperstack/packages/backend/.env   # ADMIN_EMAILS=you@example.com
docker compose -f docker-compose.prod.yml up -d --no-deps --force-recreate api worker
```

Then log out and back in — promotion happens during the OAuth callback, so an
existing session will not pick it up.

Notes that matter:

- **Matching is case-insensitive** on both sides, and only a verified address
  counts. GitHub's public profile email carries no verification guarantee, so
  the app re-checks against `/user/emails` when the address could grant admin;
  Google is checked against its `email_verified` claim.
- **Promotion is one-way.** Removing an email here never demotes an existing
  admin, so clearing the variable during an incident cannot lock you out
  mid-session. Demote from the console instead.
- **You cannot demote yourself** from the console. That guard exists so a single
  click can't leave the instance with zero admins; recovery would otherwise mean
  editing this file and logging in again.

**Billing.** There is none. `tier` is a manual flag an admin sets from
`/admin/users`. Users who bring their own OpenCode key stay unlimited on every
tier, since they pay OpenCode directly.

### Start and verify

```bash
docker compose -f docker-compose.prod.yml up -d
curl https://paperstack.nazhif.dev/health
```

Smoke test:

1. Log in via Google or GitHub.
2. Upload a new PDF and confirm indexing completes.
3. Open an existing PDF and start a chat or run auto-highlight. The first operation will trigger re-indexing, so expect slightly higher latency.
4. If `TRAINING_DATA_LOGGING_ENABLED=true`, verify chat interactions complete without errors.

### Monitor re-indexing load

Because all existing PDF embeddings were cleared, expect elevated CPU, database, and LLM API usage as users open old PDFs. Watch logs closely after deploy:

```bash
docker compose -f docker-compose.prod.yml logs -f api
```

## 15. Rollback

To go back to the version that ran before the last deploy, switch to the images kept on the box. This takes seconds and needs no build or download:

```bash
cd /opt/paperstack
for s in api web app; do docker image tag "paperstack-$s:previous" "paperstack-$s:latest"; done
docker compose -f docker-compose.prod.yml up -d --no-build
```

Right after its first deploy, `app` has no earlier image, so for that one the command reports an error you can ignore.

The next deploy from `main` replaces them as usual, so revert or fix the bad commit before merging anything else.

To go further back, find a previous commit:

```bash
cd /opt/paperstack
git log --oneline -10
```

Rollback code and rebuild:

```bash
git checkout <commit-sha>
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d
```

Only run database migrations forward. Do not casually downgrade production migrations. If old code cannot run against the newer schema, restore the `paperstack-pre-deploy-*` dump taken just before that deploy (see [Restore](#restore)); anything written since that dump is lost.

Return to the branch later:

```bash
git switch main
git pull --ff-only origin main
```

## 16. Backups

The production database lives on this VPS, in the `paperstack_postgres-data` volume, so the box is no longer disposable. PDFs are not on it: they are in the storage bucket ([Paper storage](#paper-storage)), or in their owner's GitHub repo or Google Drive.

`scripts/backup-db.sh [label]` writes a `pg_dump -Fc` of the `db` service to `~/backups/paperstack/paperstack-<label>-<UTC time>.dump`, mode 600, and prunes dumps older than 14 days (`PAPERSTACK_BACKUP_KEEP_DAYS`). It only prunes after a successful dump, so a broken backup job never eats the last good copies. Two things call it:

- The deploy job, with the label `pre-deploy`, just before migrations.
- Cron, nightly. Install it once per box as `deploy` (`crontab -e`):

```cron
17 3 * * * bash /opt/paperstack/scripts/backup-db.sh nightly >>"$HOME/backups/paperstack/backup.log" 2>&1
```

### Off-box copies

A dump that only exists on the VPS dies with the VPS, and this box has died before. Set `PAPERSTACK_BACKUP_REMOTE` and the script also copies each dump there with `rclone copy`:

1. `sudo apt install rclone`, then `rclone config` a remote, for example Backblaze B2 or Cloudflare R2 (both have free tiers far beyond a dump this size). Give the key write access to a single bucket only.
2. Put the variable in front of the cron command: `17 3 * * * PAPERSTACK_BACKUP_REMOTE=b2:my-bucket/paperstack bash /opt/paperstack/scripts/backup-db.sh nightly >>…`.
3. Run that command once by hand and check the file arrived.

The remote only receives files, so prune it with a lifecycle rule on the bucket. Never put dumps in a GitHub repository: they contain user data. Until a remote is set up, pull a copy from your own machine now and then: `scp deploy@<your-vps-ip>:backups/paperstack/<file>.dump .`.

### Restore

The same steps cover rolling back a migration and rebuilding a lost box (on a new box, after §§3–9, with the dump copied to the box first):

```bash
cd /opt/paperstack
compose=(docker compose -f docker-compose.prod.yml)
"${compose[@]}" stop api worker
"${compose[@]}" up -d --wait db
"${compose[@]}" exec -T db sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
"${compose[@]}" exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --exit-on-error --single-transaction' < ~/backups/paperstack/<file>.dump
"${compose[@]}" exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c ANALYZE'
"${compose[@]}" up -d api worker
```

`dropdb` deletes the current data, so take a dump of it first if there is anything in it you might still want. Restore a dump only into the same Postgres major version (17) or a newer one.

A dump also brings back accounts that were deleted after it was made. If their owner had already asked for it when the dump was made, the waiting job is in the dump too, and the worker deletes them again. The others have to be deleted by hand: `docker compose logs worker | grep 'Deleted account'` lists their ids.

### The env file

Back up this file securely, separately from the dumps:

```text
/opt/paperstack/packages/backend/.env
```

It holds the database password as well as every API key, and a dump is no use if `ENCRYPTION_KEY` is lost, because the encrypted OAuth and API tokens inside it cannot be read without it. Do not store this env file in GitHub.

## 17. Running More Projects On The Same VPS

Use the same pattern for each project:

```text
/opt/project-a
/opt/project-b
/opt/paperstack
```

Assign unique localhost ports per project:

```text
Paperstack frontend: 127.0.0.1:3001
Paperstack new app:  127.0.0.1:3011
Paperstack backend:  127.0.0.1:8001
Next project web:    127.0.0.1:3002
Next project api:    127.0.0.1:8002
```

Create one Nginx site per domain:

```text
/etc/nginx/sites-available/paperstack
/etc/nginx/sites-available/another-project
```

This keeps Nginx as the single public entry point on ports `80` and `443`, while Docker services stay private on `127.0.0.1`.

If the VPS grows to many projects, consider replacing host Nginx with Caddy or Traefik for automatic container-aware routing. For now, host Nginx is simpler and reliable.

## 18. Local Development After Deployment

Local development still works without Docker:

```env
FRONTEND_URL=http://localhost:5173
BACKEND_URL=http://localhost:8000
VITE_API_URL=/v1
```

Run locally from the repo root:

```bash
pnpm dev
```

Local app URL:

```text
http://localhost:5173/
```

The new app runs beside it, at `http://localhost:5174/`. To sign in there, make a GitHub OAuth app with the callback `http://localhost:5174/v2/auth/github/callback` (and add `http://localhost:5174/v2/auth/google/callback` to the Google client, if you use it), then set:

```env
APP_URL=http://localhost:5174
GITHUB_LOGIN_CLIENT_ID=...
GITHUB_LOGIN_CLIENT_SECRET=...
APP_ALLOWED_EMAILS=*
```

Use Chrome or Firefox for this. The session cookie is only sent over a secure connection, and Safari doesn't count `http://localhost` as one.

Old GitHub Pages path is no longer used:

```text
http://localhost:5173/Paperstack
```

## 19. Troubleshooting

If containers fail to build:

```bash
docker compose -f docker-compose.prod.yml build --no-cache
docker compose -f docker-compose.prod.yml logs --tail=100
```

If the frontend build fails with `ERR_PNPM_IGNORED_BUILDS` for `esbuild`, make sure your VPS has the latest repo version. `package.json` should include `"packageManager": "pnpm@10.31.0"`, and `pnpm-workspace.yaml` should include:

```yaml
onlyBuiltDependencies:
  - esbuild
```

Then rebuild:

```bash
git switch main
git pull --ff-only origin main
docker compose -f docker-compose.prod.yml build --no-cache web
```

If backend fails to start:

```bash
docker compose -f docker-compose.prod.yml logs -f api
docker compose -f docker-compose.prod.yml run --rm api uv run python -c "from app.core.config import settings; print(settings.FRONTEND_URL)"
```

If the site works but PDFs stay "Not indexed" or summaries never finish, look at the worker:

```bash
docker compose -f docker-compose.prod.yml ps worker      # should be healthy
docker compose -f docker-compose.prod.yml logs --tail=100 worker
```

If migrations fail, check:

```text
docker compose -f docker-compose.prod.yml ps db      (should be healthy)
docker compose -f docker-compose.prod.yml logs db
DATABASE_URL host is db and its password matches POSTGRES_PASSWORD
Alembic migration output
```

If Google login fails, check:

```text
GOOGLE_CLIENT_ID
GOOGLE_CLIENT_SECRET
BACKEND_URL=https://paperstack.nazhif.dev
Google authorized redirect URI
OAuth consent publishing status
```

If frontend API calls fail, check:

```text
VITE_API_URL=/v1 build arg in docker-compose.prod.yml
Nginx /v1/ proxy target 127.0.0.1:8001
Backend container logs
FRONTEND_URL=https://paperstack.nazhif.dev
```

If direct frontend routes return 404, check:

```text
packages/frontend/nginx.conf has try_files fallback
Host Nginx location / proxies to 127.0.0.1:3001
Frontend container is running
```

If PDF uploads fail with HTTP 413, increase:

```nginx
client_max_body_size 50M;
```

If Certbot fails, check DNS and Nginx:

```bash
dig paperstack.nazhif.dev
sudo nginx -t
sudo systemctl status nginx
```
