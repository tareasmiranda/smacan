#!/usr/bin/env bash
# Usage: ./deploy.sh [file1.py file2.py ...]   (defaults to main.py)
source "$(dirname "$0")/common.sh"

FILES=("$@")
[[ ${#FILES[@]} -eq 0 ]] && FILES=(main.py)

for f in "${FILES[@]}"; do
    [[ -f "$f" ]] || { echo "missing file: $f" >&2; exit 1; }
done

echo "Uploading to $PORT:"
for f in "${FILES[@]}"; do
    mp fs cp "$f" ":$f"
    echo "  ✓ $f"
done

echo "Resetting board..."
mp reset
echo "Done."