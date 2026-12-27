# Reverse proxy

A reverse proxy gives Endurain a domain name and an HTTPS certificate. Point your DNS provider at your external IP and open ports 80 and 443 on your firewall first. Then set `ENDURAIN_HOST` (for example `https://endurain.yourdomain.com`), `BEHIND_PROXY=true` and `TRUSTED_PROXIES` (your proxy address, CIDR or hostname; see [Advanced setup](advanced-setup.md#trusted_proxies-examples)) in `.env`, and run `sudo docker compose up -d`.

## Caddy

Caddy runs outside Docker, so your distribution handles its updates.

!!! note
    On older distributions (Ubuntu 22.04 and older) you need to add Caddy's repository first, as described in the [Caddy documentation](https://caddyserver.com/docs/install#debian-ubuntu-raspbian). This is not needed on Debian 13 or Ubuntu 24.04.

```bash
sudo apt update -y
sudo apt install caddy -y
```

Open `/etc/caddy/Caddyfile`, delete the default content and paste:

```conf
endurain.yourdomain.com {
        reverse_proxy localhost:8080
}
```

Restart Caddy and check its output:

```bash
sudo systemctl restart caddy
sudo journalctl -u caddy
```

Caddy on the host reaches Endurain through the published port, so Endurain sees each request coming from the gateway of its Docker network, not from `127.0.0.1`. A container service name such as `caddy` does not resolve here, and with `BEHIND_PROXY=true` the container refuses to start when `TRUSTED_PROXIES` has no usable entry. Look up the gateway of the stack's network (Compose names it after the folder, `endurain_default` for `/var/opt/endurain`):

```bash
sudo docker network inspect endurain_default --format '{{range .IPAM.Config}}{{.Gateway}}{{end}}'
```

Set `TRUSTED_PROXIES` in `.env` to that address, for example `TRUSTED_PROXIES=172.18.0.1`, and run `sudo docker compose up -d`. The address stays the same while the network exists; if you remove and recreate the network, look it up again.

## Nginx Proxy Manager

Nginx Proxy Manager is a pre-built Docker image. See its [installation guide](https://nginxproxymanager.com/guide/).

Below is an example for the **Advanced** tab of the proxy host. The section labels shown in the NPM UI (`Let's Encrypt SSL`, `Asset Caching`, etc.) are comments and **must** be prefixed with `#`, otherwise Nginx fails to start with an `unknown directive` error.


```conf
# ------------------------------------------------------------
# endurain.yourdomain.com
# ------------------------------------------------------------

map $scheme $hsts_header {
    https "max-age=63072000; preload";
}

server {
    set $forward_scheme http;
    set $server "your_server_ip";
    set $port 8080;

    listen 80;
    listen [::]:80;

    listen 443 ssl;
    listen [::]:443 ssl;

    server_name endurain.yourdomain.com;

    http2 on;
    # Let's Encrypt SSL

    include conf.d/include/letsencrypt-acme-challenge.conf;
    include conf.d/include/ssl-cache.conf;
    include conf.d/include/ssl-ciphers.conf;
    ssl_certificate /etc/letsencrypt/live/npm-21/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/npm-21/privkey.pem;
    # Asset Caching

    include conf.d/include/assets.conf;
    # Block Exploits

    include conf.d/include/block-exploits.conf;
    # HSTS (ngx_http_headers_module is required) (63072000 seconds = 2 years)

    add_header Strict-Transport-Security $hsts_header always;
    # Force SSL

    include conf.d/include/force-ssl.conf;

    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $http_connection;
    proxy_http_version 1.1;

    access_log /data/logs/proxy-host-18_access.log proxy;
    error_log /data/logs/proxy-host-18_error.log warn;

    location / {
        # HSTS (ngx_http_headers_module is required) (63072000 seconds = 2 years)

        add_header Strict-Transport-Security $hsts_header always;

        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $http_connection;
        proxy_http_version 1.1;
        # Proxy!

        include conf.d/include/proxy.conf;
    }
    # Custom

    include /data/nginx/custom/server_proxy.conf;
}
```

!!! note
    The `preload` in the example `Strict-Transport-Security` header only takes effect after you submit your domain to [hstspreload.org](https://hstspreload.org), and removal from the preload list takes months. Endurain sends its own `Strict-Transport-Security` header in deployed environments and adds `preload` only when `HSTS_PRELOAD` is `true` (see [Advanced setup](advanced-setup.md)); keep the two consistent.

## Serve the web app separately

The Endurain image serves the API and the web app together, and most installs should keep it that way. You can also serve the web app from its own container, a web server or a CDN, for example to run several API replicas that do nothing but answer the API.

The web app and the API must share one address, the one in `ENDURAIN_HOST`: the proxy sends the API's paths to Endurain and everything else to the web app. A web app on another domain or subdomain than the API does not work, because the API refuses sign-ins from any other origin.

| Path | Goes to |
| ---- | ------- |
| `/api/*`, including the WebSocket at `/api/v1/ws` | Endurain |
| Everything else | The web app |

Run the same version of the web app and of the API, and update them together.

### With the endurain-web image

`ghcr.io/endurain-project/endurain-web` has the same tags as the Endurain image. It listens on port `8080`, runs as a non-root user and needs no volume. Set `SERVE_FRONTEND=false` on the API and add the container:

```yaml
services:
  endurain:
    # Your existing service, plus:
    environment:
      SERVE_FRONTEND: "false"

  endurain-web:
    image: ghcr.io/endurain-project/endurain-web:latest
    restart: unless-stopped
```

With Caddy in the same Docker network:

```conf
endurain.yourdomain.com {
        handle /api/* {
                reverse_proxy endurain:8080
        }
        handle {
                reverse_proxy endurain-web:8080
        }
}
```

With Nginx, replace the single `location /` of your proxy with:

```conf
location /api/ {
    proxy_pass         http://endurain:8080;
    proxy_http_version 1.1;
    proxy_set_header   Host $host;
    proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header   X-Forwarded-Proto $scheme;
    proxy_set_header   Upgrade $http_upgrade;
    proxy_set_header   Connection "upgrade";
}

location / {
    proxy_pass       http://endurain-web:8080;
    proxy_set_header Host $host;
}
```

The image sends the security headers the API sends with the web app, and tells browsers to keep the hashed files and to check `index.html` on every visit. It reads two variables, which mean the same as [on the API](advanced-setup.md#supported-environment-variables); set them on both containers:

| Variable | Effect |
| -------- | ------ |
| `CSP_ADDITIONAL_CONNECT_SRC` | Extra origins in the `connect-src` directive |
| `HSTS_PRELOAD` | Adds `preload` to the `Strict-Transport-Security` header |

One header is wider than the API's. The API names the exact map tile server and storage origin in its `Content-Security-Policy`. The image does not know them, so it allows images and media from any `https` address.

The browser fetches map tiles, and the image allows only the OpenStreetMap and Stadia Maps servers for that. With a custom tile server or MapLibre style, add its origin to `CSP_ADDITIONAL_CONNECT_SRC`, for example `https://maps.example.com`. Without it the map shows only the tracks.

### With a CDN or your own web server

Each release has the built web app as `endurain-web-<version>.tar.gz`, with a `.sha256` file to check it. The files are the same for every install, so nothing in them needs editing. Set `SERVE_FRONTEND=false` on the API and configure the server to:

- Send `/api/*` to Endurain, with WebSocket support and without caching.
- Answer a path that has no file and no file extension, such as `/activity/1`, with `index.html` and status `200`.
- Answer a missing file, such as `/assets/old.js`, with `404` and not with `index.html`.
- Send `Cache-Control: public, max-age=31536000, immutable` for `/assets/*`, and `Cache-Control: no-cache` for every other file.
- Serve `.mjs` files as `text/javascript`. Maps do not load otherwise.
- Send the security headers. Copy them from [the configuration of the image](https://github.com/endurain-project/endurain/blob/master/docker/web/default.conf.template). The files themselves carry only a fallback policy, which cannot stop another site from framing the page.

A CDN in front of the API is a proxy too: add its addresses to `TRUSTED_PROXIES`.

## Access your instance

Open `https://endurain.yourdomain.com`. On a new installation, complete the onboarding with the setup token from the server log, as described in [First sign-in](quick-start.md#first-sign-in). Afterwards, sign in with the administrator account you created.
