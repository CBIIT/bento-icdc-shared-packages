# JBrowse reference indexing demo

Run from the repository root with Docker Compose v2.

```bash
docker compose -f examples/jbrowse-reference/compose.yml run --build --rm loader
curl -fsS 'http://127.0.0.1:9202/demo-jbrowse-references/_search?pretty'
docker compose -f examples/jbrowse-reference/compose.yml down
```

Compose starts Neo4j and OpenSearch. The loader seeds three synthetic file
records in Neo4j and creates tiny, header-only BAM and VCF files locally. It
collects reference documents directly from Neo4j, then repeats collection through
a minimal OpenSearch files index. It then remaps the stored evidence without
the files, asserting that both documents match the demo assembly and that the
BAM sidecar is excluded. Expect two documents keyed `DEMO:BAM` and `DEMO:VCF`.

The local fixtures replace the file service. The demo does not start the Bento
loader, fetch signed URLs or assembly files, or render tracks in JBrowse. The
OpenSearch endpoint is loopback-only and security is disabled for this demo.
The demo credentials and catalog are for synthetic data only. If OpenSearch
fails a host bootstrap check, see the
[OpenSearch Docker instructions](https://docs.opensearch.org/2.19/install-and-configure/install-opensearch/docker/)
for the required `vm.max_map_count` and memory settings.

## Restore a Neo4j dump and index the restored records

Use a development dump and header files approved for this local setup. Neo4j
runs on `neo4j:5.26-community`. OpenSearch is bound to the local machine with
security disabled. Stop the synthetic demo stack before starting the dump stack
if it already owns any of the host ports below.

| Service | Address on your Mac |
| --- | --- |
| Neo4j Browser | [http://localhost:7475](http://localhost:7475) |
| Neo4j Bolt | `bolt://localhost:7688` |
| OpenSearch | [http://127.0.0.1:9202](http://127.0.0.1:9202) |

The Neo4j host ports let the demo run alongside a local Neo4j on ports
`7474` and `7687`. If Browser prompts for a connection URI, enter
`bolt://localhost:7688` explicitly. Services inside Compose use
`bolt://neo4j:7687` and `http://opensearch:9200`.

### Configure the dump stack

Run from the repository root in the same terminal throughout:

```bash
dump_compose() {
  docker compose -p jbrowse-dump \
    -f examples/jbrowse-reference/compose.yml \
    -f examples/jbrowse-reference/compose.dump.yml "$@"
}
```

The Neo4j username is `neo4j`. To choose the initial password, enter it at the
hidden prompt and export it before starting Neo4j. Compose uses the same value
for its health check.

```bash
printf 'Neo4j password: '
IFS= read -rs NEO4J_PASSWORD
printf '\n'
export NEO4J_PASSWORD
```

If the variable is unset or empty, Compose uses `demo-password`. If the volume
already has credentials, use its existing password for `NEO4J_PASSWORD` so the
health check can log in. See
[Neo4j's Docker authentication settings](https://neo4j.com/docs/operations-manual/current/docker/introduction/).

The restore service defaults to
`examples/jbrowse-reference/data/neo-4-j-neo4j-Jul-28-2026-15-50-50.dump`, beside the
Dockerfile. It mounts the file read-only as `/backups/neo4j.dump`. To select a
different dump, set `NEO4J_DUMP` to its absolute path before running the restore.

### Run the dump setup in order

Run the commands one at a time from the repository root.

#### 1. Download the Neo4j image

```bash
docker pull neo4j:5.26-community
```

#### 2. Load and migrate the dump in temporary containers

The restore command creates the `neo4j` database from the dump. Both commands
use temporary containers that share the same data volume as the Neo4j server.

If the dump stack's Neo4j server is already running, stop it first:

```bash
dump_compose stop neo4j
```

This stops the Neo4j container in the `jbrowse-dump` project so the restore and
migration commands can access its data volume offline.

Load the dump once into a fresh volume:

```bash
dump_compose run --rm neo4j-restore
```

The restore service creates the `neo4j` database in the persistent
`jbrowse-dump_neo4j-dump-data` volume. Compose removes the temporary restore
container when the command exits. For the default dump, the first run reported
`Done` and then warned that the loaded store used `SF4.3.0`. A second restore
reported `Database already exists: neo4j` because the first run had already
written the database. If you see that sequence for the intended dump, skip
further restore attempts and proceed to migration.

If the dump cannot be read, check its path and file permissions. To restore a
different dump separately, use a new Compose project name to get a fresh volume
and make sure its host ports are free before starting it. See
[Neo4j's offline dump and load instructions](https://neo4j.com/docs/operations-manual/current/docker/dump-load/).

**Migrate the default dump before starting the server.**

A plain `neo4j-admin database migrate neo4j` stopped because the default dump
had legacy BTREE indexes. With Neo4j still stopped, run the command that resolved
that error:

```bash
dump_compose run --rm --no-deps neo4j \
  neo4j-admin database migrate --force-btree-indexes-to-range neo4j
```

This upgrades the database in the existing volume from `SF4.3.0` to
`record-standard-1.1` and replaces legacy BTREE indexes with RANGE equivalents.
Keep the original dump for future restores. If a different dump already uses a
supported store format, skip migration. For other legacy dumps, see
[Neo4j's migration guide](https://neo4j.com/docs/upgrade-migration-guide/current/version-5/migration/migrate-databases/).

#### 3. Start Neo4j and verify the connection

```bash
dump_compose up -d --wait neo4j
```

The first startup attempt failed with `bind: address already in use` on
`127.0.0.1:7474`. To identify the listener on macOS, run:

```bash
lsof -nP -iTCP:7474 -sTCP:LISTEN
```

A separate local Neo4j was using the default ports. The fix was to publish the
dump instance on host ports `7475` and `7688`. If your checkout still has the
original port mappings, set the base `compose.yml` mappings under
`services.neo4j` to:

```yaml
ports:
  - "127.0.0.1:7475:7474"
  - "127.0.0.1:7688:7687"
```

Then rerun `dump_compose up -d --wait neo4j`. This remaps the host connection
without reloading or migrating the database again. Open
[Neo4j Browser](http://localhost:7475) and use `bolt://localhost:7688` as the
connection URI.

A successful `--wait` means the Neo4j health check ran `RETURN 1` with the
configured credentials. To check the password manually against the dump instance,
run:

```bash
dump_compose exec neo4j cypher-shell -u neo4j -d neo4j
```

Enter the password at the prompt and run `RETURN 1;`. To confirm the restored
graph contains data, run `MATCH (n) RETURN count(n) AS nodes;`.

#### 4. Start OpenSearch

After Neo4j is healthy, start OpenSearch and wait for its health check:

```bash
dump_compose up -d --wait opensearch
```

### Index the restored records

Place an `es_config.yml`, `reference_index.yml`, and your reference catalog
in a local directory named `jbrowse-input`. Start from
[`es_config.dump.example.yml`](es_config.dump.example.yml) and adjust the query
to the restored schema. It must return `uuid`, `study_code`, `file_format`,
and `file_name`. Set the file service URL for those UUIDs. In
`reference_index.yml`, define a `type: reference` entry with your chosen
`index_name`. The dump provides metadata. The loader fetches the BAM and VCF
headers through the file service.

```bash
dump_compose run --build --rm \
  --volume "$PWD/jbrowse-input:/input:ro" loader \
  icdc-jbrowse-reference /input/es_config.yml \
  --definitions /input/reference_index.yml --from-neo4j
```

After the run, query the configured reference index at
`http://127.0.0.1:9202/<index_name>/_search?pretty`. This path uses the restored
graph directly. The synthetic demo remains available through the base Compose
file.

## Run against the wheel from a published release

Use the same example files from the source tag. Put the downloaded
`icdc_jbrowse_reference-<version>-py3-none-any.whl` by itself in a local
`release-assets` directory. From the tagged checkout, run:

```bash
docker compose -f examples/jbrowse-reference/compose.yml run --build --rm \
  -v "$PWD/release-assets:/wheels:ro" loader sh -ec '
    python -m venv /tmp/released-package
    set -- /wheels/icdc_jbrowse_reference-*.whl
    test "$#" -eq 1
    test -f "$1"
    /tmp/released-package/bin/python -m pip install -c /tmp/build/constraints.txt "$1[neo4j]"
    /tmp/released-package/bin/python -m pip check
    /tmp/released-package/bin/icdc-jbrowse-reference --help
    /tmp/released-package/bin/python /demo/index_reference.py
  '
```

The fresh environment imports the downloaded wheel. Finish the deployed check
in a staging Bento environment using the package's
[Bento integration instructions](../../packages/icdc-jbrowse-reference/README.md#use-in-the-bento-loader).
Run the real files-index and reference steps on a staging study with BAM and
VCF examples. Check the resulting evidence and expected assembly in OpenSearch,
then open the study in JBrowse and confirm that the assembly and tracks load.
This last check needs Bento's actual indices YAML, file-service credentials
where applicable, and the viewer's catalog and assembly assets.
