#!/usr/bin/env bash
# Loads the selected dump into an empty data volume, then upgrades its store
# format for this Neo4j version. Uses /upgraded/neo4j.dump when
# upgrade-legacy.sh produced one. Existing data is left alone unless
# NEO4J_FORCE_RESTORE=true.
set -euo pipefail

database=neo4j
marker=/data/.restored-dump

if [[ -d "/data/databases/${database}" && "${RESTORE_FORCE:-false}" != "true" ]]; then
  echo "Database '${database}' already exists (restored from: $(cat "${marker}" 2>/dev/null || echo unknown))."
  echo "Skipping restore. Set NEO4J_FORCE_RESTORE=true or remove the volume to reload."
  exit 0
fi

backups=/backups
if [[ -s "/upgraded/${database}.dump" ]]; then
  backups=/upgraded
elif [[ ! -s "${backups}/${database}.dump" ]]; then
  echo "No dump found at ${backups}/${database}.dump. Check NEO4J_DUMP." >&2
  exit 1
fi

echo "Loading ${RESTORE_DUMP_LABEL:-dump} into database '${database}' from ${backups}..."
neo4j-admin database load "${database}" --from-path="${backups}" --overwrite-destination=true
rm -f "/upgraded/${database}.dump"

# Dumps from Neo4j 4.3/4.4 can contain BTREE indexes that Neo4j 5 opens only after migration.
echo "Migrating database '${database}' to the current store format..."
neo4j-admin database migrate --force-btree-indexes-to-range "${database}"

echo "${RESTORE_DUMP_LABEL:-unknown}" > "${marker}"
echo "Restore complete."
