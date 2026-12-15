#!/usr/bin/env bash
# Loads the selected dump before Neo4j starts. Existing data is left alone
# unless a force restore was requested.
set -euo pipefail

database=neo4j
marker=/data/.restored-dump
dump=/backups/neo4j.dump

if [[ -d "/data/databases/${database}" && "${RESTORE_FORCE:-false}" != "true" ]]; then
  echo "Database '${database}' already exists (restored from: $(cat "${marker}" 2>/dev/null || echo unknown))."
  echo "Skipping restore. Set NEO4J_FORCE_RESTORE=true or remove the volume to reload."
  exit 0
fi

if [[ ! -s "${dump}" ]]; then
  echo "No dump found at ${dump}. Check NEO4J_DUMP." >&2
  exit 1
fi

echo "Loading ${RESTORE_DUMP_LABEL:-dump} into database '${database}'..."
neo4j-admin load --from="${dump}" --database="${database}" --force

echo "${RESTORE_DUMP_LABEL:-unknown}" > "${marker}"
echo "Restore complete."
