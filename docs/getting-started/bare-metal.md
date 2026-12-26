# Bare-Metal Installation Guide

This guide explains how to install **Endurain** bare-metal on Debian without Docker.

## Platform requirements

- Python 3.15 or newer (`requires-python` in `backend/pyproject.toml`).
- glibc 2.27 or newer on x86_64 and aarch64. The locked dependencies (`numpy`, `pillow`, `psycopg-binary`) ship prebuilt wheels for `manylinux_2_27` and later, so an older libc falls back to building them from source.
- On musl (Alpine, the Docker image), musl 1.2 or newer (`musllinux_1_2`).

These floors come from the wheels in `backend/uv.lock`; recheck them when dependencies are updated.

## 1. Install Required Dependencies

```bash
apt install -y \
  build-essential \
  git \
  curl \
  python3-dev
```

## 2. Install Required Runtime Tools

Install the required tools from their official sources:

- uv (Python) → https://docs.astral.sh/uv/
- Node.js 26 → https://nodejs.org/en/download
- PostgreSQL 17 or later → https://www.postgresql.org/download/ (the build must include ICU, as the official packages and the `postgres` image do; Endurain's case-insensitive search relies on it, and it must be built with lz4, as they are, because the samples migration sets `COMPRESSION lz4`)

## 3. Download Endurain Release

Run the following command to download and unpack the latest release.

```bash
mkdir -p /path/to/endurain
cd /path/to/endurain

TAG=$(curl -s https://api.github.com/repos/endurain-project/endurain/releases | grep -oP '"tag_name": "\K([^"]+)' | head -n 1)
curl -L "https://github.com/endurain-project/endurain/archive/refs/tags/$TAG.tar.gz" \
  | tar xz
EXTRACTED=$(ls -d endurain-*)
shopt -s dotglob
mv "$EXTRACTED"/* .
shopt -u dotglob
rm -rf "$EXTRACTED"
```

## 4. Create Environment Configuration

Prepare data storage.

```bash
mkdir -p /path/to/endurain_data/{data,logs}
```

Copy the provided example.

```bash
cp /path/to/endurain/.env.example /path/to/endurain/.env
```

The `DB_PASSWORD`, `SECRET_KEY` and `FERNET_KEY` values in `.env.example` are published, so anyone can read them, and Endurain refuses to start while any of them is still set. Generate your own and paste them into your `.env` file. You can run the commands below or use the [Secret Generators](../tools.md#secret-generators) tool. `DB_PASSWORD` is also the password you give the `endurain` database user in step 7.

```bash
openssl rand -hex 32 # DB_PASSWORD
openssl rand -hex 32 # SECRET_KEY
openssl rand -base64 32 | tr '+/' '-_' # FERNET_KEY
```

Edit `.env` file.

```bash
nano /path/to/endurain/.env
```

Adjust the environment variables and set keys. You definitely have to adjust `FRONTEND_DIR`, `BACKEND_DIR` and `DB_HOST`.  
Environment variables are explained in the [Environment Variables Guide](advanced-setup.md).

```env
DB_HOST=localhost
BACKEND_DIR="/path/to/endurain/backend/app"
FRONTEND_DIR="/path/to/endurain/frontend/dist"
DATA_DIR="/path/to/endurain_data/data"
LOGS_DIR="/path/to/endurain_data/logs"
OPENBLAS_NUM_THREADS=1
```

Keep `OPENBLAS_NUM_THREADS=1`, which the Docker image sets for you. Without it, activity imports fail on a host with many CPU threads. See [Troubleshooting](troubleshooting.md#every-activity-file-is-refused-for-its-memory).

## 5. Build the Frontend

```bash
cd /path/to/endurain/frontend
npm ci
npm run build
```

Create `env.js`. Edit the URL if you use a reverse proxy.

```bash
cat << 'EOF' > /path/to/endurain/frontend/dist/env.js
window.env = {
  ENDURAIN_HOST: "http://YOUR_SERVER_IP:8080",
};
EOF
```

## 6. Set Up the Backend

```bash
cd /path/to/endurain/backend

uv sync --no-dev
```

## 7. Setup Postgres Database

Run the following commands to create a PostgreSQL user and database for Endurain:

```bash
sudo -u postgres createuser -P endurain
sudo -u postgres createdb -O endurain -E UTF8 -T template0 endurain
```

Check that the database is encoded in UTF8:

```bash
sudo -u postgres psql -d endurain -c "SHOW server_encoding;"
```

Endurain's text search needs a UTF8 database and refuses to start on any other encoding (such as `SQL_ASCII` or `LATIN1`). A database's encoding is fixed when it is created, and setting `client_encoding` does not change it: create a new database with `-E UTF8 -T template0` as above, and move an existing one by dumping it and restoring the dump into the new database.

## 8. Systemd Service

This is an example how you could set up your systemd service.

```bash
cat << 'EOF' > /etc/systemd/system/endurain.service
[Unit]
Description=Endurain FastAPI Backend
After=network.target postgresql.service

[Service]
WorkingDirectory=/path/to/endurain/backend/app
EnvironmentFile=/path/to/endurain/.env
ExecStart=/path/to/endurain/backend/.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8080
Restart=always
RestartSec=5
User=root
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
```

Enable and start the service.

```bash
systemctl daemon-reload
systemctl enable endurain
systemctl start endurain
```

## 9. (Optional) Reverse Proxy with Nginx

If you want to serve Endurain over HTTPS on a standard domain, you can put Nginx in
front of the service. Endurain serves **both** the frontend and the API from the same
origin (the uvicorn process on port `8080`), so a single `location /` is enough — you
do **not** need a separate `location` block for the backend or for static assets.

```conf
# Redirect plain HTTP to HTTPS
server {
    listen 80;
    listen [::]:80;
    server_name endurain.yourdomain.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    listen [::]:443 ssl;
    http2 on;

    server_name endurain.yourdomain.com;

    # Adjust to your certificate paths
    ssl_certificate     /etc/letsencrypt/live/endurain.yourdomain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/endurain.yourdomain.com/privkey.pem;
    include /etc/letsencrypt/options-ssl-nginx.conf;

    # Endurain accepts large uploads (activity files, bulk imports, media).
    # Nginx defaults to 1m, which causes 413 errors — raise it generously.
    client_max_body_size 2000m;

    location / {
        include            proxy_params;
        proxy_http_version 1.1;
        proxy_set_header   Upgrade $http_upgrade;
        proxy_set_header   Connection "upgrade";
        proxy_pass         http://127.0.0.1:8080;
    }
}
```

When running behind a reverse proxy, make sure `ENDURAIN_HOST` in `env.js` (step 5) and
in your `.env` match the public URL (e.g. `https://endurain.yourdomain.com`). Set
`TRUSTED_PROXIES` in your `.env` to the address of the proxy (for example `127.0.0.1`), so
Endurain reads the client address from `X-Forwarded-For` only when it comes from the proxy.
`BEHIND_PROXY` is read only by the container entrypoint, so it has no effect here. Uvicorn
honours the forwarded protocol headers by default, but only from `127.0.0.1` and `::1`. If
the proxy runs on another address, set `FORWARDED_ALLOW_IPS` to that address in your `.env`.

## 10. Update to a new version of Endurain.

Remove old version and get the latest.

```bash
systemctl stop endurain
rm -rf /path/to/endurain/*
cd /path/to/endurain

TAG=$(curl -s https://api.github.com/repos/endurain-project/endurain/releases | grep -oP '"tag_name": "\K([^"]+)' | head -n 1)
curl -L "https://github.com/endurain-project/endurain/archive/refs/tags/$TAG.tar.gz" \
  | tar xz
EXTRACTED=$(ls -d endurain-*)
shopt -s dotglob
mv "$EXTRACTED"/* .
shopt -u dotglob
rm -rf "$EXTRACTED"
```

Build the Frontend.

```bash
cd /path/to/endurain/frontend
npm ci
npm run build
```

Set Up the Backend.

```bash
cd /path/to/endurain/backend
uv sync --no-dev
```

start the service.

```bash
systemctl start endurain
```
