#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
: "${HOSTINGER_VPS_HOST:?set HOSTINGER_VPS_HOST, e.g. root@srv1600947.hstgr.cloud}"
REMOTE_DIR="${REMOTE_DIR:-/opt/mindexpander/pipecat-voice-spaceship}"
ssh "$HOSTINGER_VPS_HOST" "mkdir -p '$REMOTE_DIR'"
rsync -az --delete \
  --exclude '.env' \
  --exclude '__pycache__' \
  ../../src ../../pyproject.toml ../../README.md ../../LICENSE ./ "$HOSTINGER_VPS_HOST:$REMOTE_DIR/"
ssh "$HOSTINGER_VPS_HOST" "cd '$REMOTE_DIR' && docker compose up -d --build && docker compose ps"
