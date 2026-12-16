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

## Access your instance

Open `https://endurain.yourdomain.com`. On a new installation, complete the onboarding with the setup token from the server log, as described in [First sign-in](quick-start.md#first-sign-in). Afterwards, sign in with the administrator account you created.
