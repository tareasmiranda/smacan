#!/usr/bin/env bash
# Usage: ./run.sh [file.py]   (defaults to main.py)
source "$(dirname "$0")/common.sh"
FILE="${1:-main.py}"
echo "Running $FILE on $PORT (transient — not saved to flash)..."
mp run "$FILE"