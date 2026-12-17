#!/usr/bin/env bash
set -euo pipefail
umask 077
EDGE_SOURCE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
EDGE_DEST=/var/www/edge.ai.msheriff.com
EDGE_STATE=/var/lib/edge-ai
if [[ "$EDGE_SOURCE" != /root/repos/edge.ai.msheriff.com || $EUID -ne 0 ]]; then
    echo 'Run this installer as root from the development checkout.' >&2
    exit 1
fi
cd "$EDGE_SOURCE"
.venv/bin/python -m unittest discover -s tests
printf '%s  %s\n' \
    5a1395716f7913741cc51d98581b9b1228d80987a9f7d3664106742eb06bba83 \
    .runtime/SmolLM2-135M-Instruct-Q8_0.gguf | sha256sum --check --status
printf '%s  %s\n' \
    b1b3de114215d9507409a662a501a631095a479a419584e8a2ded6304b19b4f5 \
    .runtime/LFM2.5-1.2B-Instruct-Q4_K_M.gguf | sha256sum --check --status
printf '%s  %s\n' \
    b95448d7f31a12736fbf91b081f839ff4074d8bd21bbdfc494b54bd64841dede \
    .runtime/LiquidAI_LFM2-8B-A1B-IQ2_M.gguf | sha256sum --check --status
test -x .runtime/liquid/llama-server
getent group edge-ai >/dev/null || groupadd --system edge-ai
id edge-ai >/dev/null 2>&1 || useradd --system --gid edge-ai \
    --home-dir "$EDGE_STATE" --shell /usr/sbin/nologin edge-ai
install -d -m 0755 "$EDGE_DEST"
if [[ -f "$EDGE_DEST/app.py" ]]; then
    EDGE_BACKUP="/var/backups/edge-ai-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
    tar -C "$EDGE_DEST" --exclude=.venv --exclude=.encoder-venv -czf "$EDGE_BACKUP" .
    cp /etc/systemd/system/edge-ai.service "${EDGE_BACKUP%.tar.gz}.service"
fi
if systemctl cat edge-ai.service >/dev/null 2>&1; then
    systemctl stop edge-ai.service
fi
rsync -a --exclude=.runtime --exclude=__pycache__ --exclude=.git \
    --exclude=tests --exclude=.env --exclude=.container-tools --exclude=.encoder-model --exclude=.deberta-model --exclude=.deberta-tools \
    --exclude='*.sqlite*' "$EDGE_SOURCE/" "$EDGE_DEST/"
chmod -R a+rX "$EDGE_DEST"
install -d -o edge-ai -g edge-ai -m 0700 "$EDGE_STATE"
install -d -o edge-ai -g edge-ai -m 0750 "$EDGE_STATE/runtime" "$EDGE_STATE/models"
install -o edge-ai -g edge-ai -m 0750 .runtime/llama-server "$EDGE_STATE/runtime/llama-server"
install -o edge-ai -g edge-ai -m 0640 .runtime/SmolLM2-135M-Instruct-Q8_0.gguf "$EDGE_STATE/models/SmolLM2-135M-Instruct-Q8_0.gguf"
for EDGE_PAIR in .encoder-model:encoder .deberta-model:deberta-base; do
    IFS=: read -r EDGE_CACHE EDGE_FOLDER <<< "$EDGE_PAIR"
    install -d -o edge-ai -g edge-ai -m 0700 "$EDGE_STATE/$EDGE_FOLDER"
    rsync -a --link-dest="$EDGE_SOURCE/$EDGE_CACHE" "$EDGE_CACHE/" "$EDGE_STATE/$EDGE_FOLDER/"
done
install -d -o edge-ai -g edge-ai -m 0750 "$EDGE_STATE/runtime/liquid"
install -o root -g edge-ai -m 0750 .runtime/liquid/llama-server "$EDGE_STATE/runtime/liquid/llama-server"
for EDGE_FILE in LFM2.5-1.2B-Instruct-Q4_K_M.gguf LiquidAI_LFM2-8B-A1B-IQ2_M.gguf; do
    ln -f "$EDGE_SOURCE/.runtime/$EDGE_FILE" "$EDGE_STATE/models/$EDGE_FILE"
done
python3 - <<'PY'
from pathlib import Path
from datetime import datetime, timezone
import os
import secrets
import shutil

folder = Path('/var/www/keys')
folder.mkdir(mode=0o700, exist_ok=True)
folder.chmod(0o700)
path = folder / '.env'
existing = path.read_text() if path.exists() else ''
configured = any(line.startswith('EDGE_AUTH_SECRET=') and line.partition('=')[2].strip() for line in existing.splitlines())
if not configured:
    if path.exists():
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        backup = folder / ('.env.edge-ai-backup-' + stamp)
        shutil.copy2(path, backup)
        backup.chmod(0o600)
    with path.open('a') as target:
        if existing and not existing.endswith('\n'):
            target.write('\n')
        target.write('EDGE_AUTH_SECRET=' + secrets.token_urlsafe(48) + '\n')
path.chmod(0o600)
print('Central EDGE_AUTH_SECRET configured; values withheld.')
PY
install -m 0644 deploy/edge-ai.service /etc/systemd/system/edge-ai.service
systemctl daemon-reload
systemctl enable --now edge-ai.service
curl --fail --silent --retry 10 --retry-connrefused --retry-delay 1 http://127.0.0.1:5514/healthz
if [[ ! -f /etc/letsencrypt/live/edge.ai.msheriff.com/fullchain.pem ]]; then
    install -m 0644 deploy/edge.ai.msheriff.com.http.conf /etc/nginx/sites-available/edge.ai.msheriff.com.conf
    ln -sfn /etc/nginx/sites-available/edge.ai.msheriff.com.conf /etc/nginx/sites-enabled/edge.ai.msheriff.com.conf
    nginx -t
    systemctl reload nginx
    certbot certonly --webroot --webroot-path "$EDGE_DEST" \
        --domain edge.ai.msheriff.com --non-interactive --agree-tos \
        --email msheriffusa@gmail.com --no-eff-email --keep-until-expiring
fi
install -m 0644 deploy/edge.ai.msheriff.com.conf /etc/nginx/sites-available/edge.ai.msheriff.com.conf
ln -sfn /etc/nginx/sites-available/edge.ai.msheriff.com.conf /etc/nginx/sites-enabled/edge.ai.msheriff.com.conf
nginx -t
systemctl reload nginx
