#!/usr/bin/env bash
# Upgrades dumps created by Neo4j 4.0-4.2 through Neo4j 4.4, which Neo4j 5
# cannot load directly. Dumps already in a 4.3+ store format are left for
# restore.sh unchanged. Writes the upgraded dump to /upgraded/neo4j.dump.
set -euo pipefail

dump=/backups/neo4j.dump
output=/upgraded/neo4j.dump
work=/tmp/neo4j-upgrade
as_neo4j=(su-exec neo4j:neo4j)

if [[ -d /target/databases/neo4j && "${RESTORE_FORCE:-false}" != "true" ]]; then
  exit 0
fi

rm -f "${output}"
if [[ ! -s "${dump}" ]]; then
  echo "No dump found at ${dump}. Check NEO4J_DUMP." >&2
  exit 1
fi

rm -rf "${work}"
mkdir -p "${work}/conf"
cp "${NEO4J_HOME}/conf/neo4j.conf" "${work}/conf/neo4j.conf"
cat >> "${work}/conf/neo4j.conf" <<EOF
dbms.directories.data=${work}/data
dbms.directories.logs=${work}/logs
dbms.allow_upgrade=true
dbms.security.auth_enabled=false
dbms.default_listen_address=127.0.0.1
EOF
chown -R neo4j:neo4j "${work}" /upgraded
export NEO4J_CONF="${work}/conf"

"${as_neo4j[@]}" neo4j-admin load --from="${dump}" --database=neo4j --force
version=$("${as_neo4j[@]}" neo4j-admin store-info "${work}/data/databases/neo4j" \
  | sed -n 's/^Store format version: *//p')
echo "Dump store format: ${version:-unknown}"
if [[ "${version}" == *4.3.0 ]]; then
  echo "Neo4j 5 can migrate this format directly; no 4.4 upgrade needed."
  exit 0
fi

echo "Upgrading the dump with Neo4j 4.4..."
"${as_neo4j[@]}" neo4j start
status=""
for _ in $(seq 150); do
  status=$("${as_neo4j[@]}" cypher-shell -d system --format plain \
    "SHOW DATABASE neo4j YIELD currentStatus RETURN currentStatus" 2>/dev/null | tail -n 1 || true)
  [[ "${status}" == '"online"' ]] && break
  sleep 2
done
"${as_neo4j[@]}" neo4j stop
if [[ "${status}" != '"online"' ]]; then
  echo "Neo4j 4.4 could not upgrade the dump (status: ${status:-unknown})." >&2
  tail -n 40 "${work}/logs/debug.log" >&2 || true
  exit 1
fi

"${as_neo4j[@]}" neo4j-admin dump --database=neo4j --to="${output}.tmp"
mv "${output}.tmp" "${output}"
rm -rf "${work}"
echo "Upgraded dump ready for Neo4j 5."
