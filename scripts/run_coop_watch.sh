#!/usr/bin/env bash
# Фоновый watcher Cursor ↔ Gemini (локально, 152-ФЗ)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
INTERVAL="${COOP_INTERVAL_SEC:-90}"
echo "[coop_watch] repo=$ROOT interval=${INTERVAL}s"
exec python3 "$ROOT/scripts/coop_agent.py" --watch --interval "$INTERVAL"