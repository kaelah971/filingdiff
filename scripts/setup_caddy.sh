#!/bin/bash
# Stable HTTPS entrypoint for FilingDiff:
#   https://filingdiff.38.49.217.165.sslip.io -> Caddy (80/443) -> Next.js (127.0.0.1:3000)
# Run as root on the VPS. `sslip.io` resolves the embedded IP (38.49.217.165) automatically.
set -euo pipefail

HOST="filingdiff.38.49.217.165.sslip.io"

if ! command -v caddy >/dev/null 2>&1; then
  DEBIAN_FRONTEND=noninteractive apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y caddy
fi

if [ -f "$(dirname "$0")/Caddyfile" ]; then
  cp "$(dirname "$0")/Caddyfile" /etc/caddy/Caddyfile
else
  cat > /etc/caddy/Caddyfile <<EOF
$HOST {
	encode zstd gzip
	reverse_proxy 127.0.0.1:3000
}
EOF
fi

if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow 80/tcp comment filingdiff-web >/dev/null || true
  ufw allow 443/tcp comment filingdiff-web >/dev/null || true
fi

systemctl enable caddy >/dev/null 2>&1 || true
systemctl reload caddy 2>/dev/null || systemctl restart caddy
sleep 4

curl -fsS -o /dev/null "https://$HOST/api/health"
echo "OK: https://$HOST"
