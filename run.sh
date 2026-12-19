#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR="${1:-$PWD}"
export LITE_CODE_DIR="$(cd "$TARGET_DIR" && pwd)"
export LITE_CODE_PORT="${LITE_CODE_PORT:-4173}"
python3 "$SCRIPT_DIR/server.py"
