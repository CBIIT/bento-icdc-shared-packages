#!/usr/bin/env bash
set -euo pipefail
shopt -s nullglob

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
manifests=(packages/*/pyproject.toml)
if (( ${#manifests[@]} == 0 )); then
  echo "Expected Python package manifests under packages/." >&2
  exit 1
fi

python="${PYTHON:-python}"
packages=()
for manifest in "${manifests[@]}"; do
  packages+=(-e "./${manifest%/pyproject.toml}")
done

"$python" -m pip install --constraint security/constraints.txt "${packages[@]}" "$@"
"$python" -m pip check
