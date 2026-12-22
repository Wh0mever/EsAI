#!/usr/bin/env bash
set -euo pipefail

# Renew Let's Encrypt certificates via webroot and reload nginx.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."

WEBROOT="/var/www/certbot"

# --no-deps обязателен: без него compose «догоняет» зависимости certbot и после правки .env
# пересоздаёт базу посреди дня (22.12.2026, 03:00 UTC — 13 секунд ответов 500).
docker compose run --rm --no-deps certbot renew --webroot -w "$WEBROOT"

# Reload nginx (works for both HTTP and HTTPS modes)
docker compose exec nginx nginx -s reload || true

echo "Renewal complete and nginx reloaded"
