#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="${HOME}/repos/mnky9800n.github.io"
CACHE_DIR="${HOME}/.cache/troubled-teens-map"
export PATH="${HOME}/.local/bin:${PATH}"

cd "${REPO_DIR}"
git fetch origin master
git reset --hard origin/master

uv run .github/scripts/update_troubled_teens_map.py \
  --refresh-sources \
  --raw-dir "${CACHE_DIR}" \
  --out troubled-teens-map/data/facilities.json

if git diff --quiet troubled-teens-map/data/facilities.json; then
  echo "Dataset unchanged; nothing to commit."
  exit 0
fi

git add troubled-teens-map/data/facilities.json
git commit -m "Update troubled-teens-map data"
git push origin master
