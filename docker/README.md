# Local development with Docker

Docker Compose setup for running ICDC services locally. It currently runs a
Neo4j database that is restored automatically from a dump. An optional profile
adds OpenSearch and the JBrowse reference indexing loader.

```text
docker/
├── compose.yml                               # All local services
├── .env.example                              # Settings to copy into .env
├── jbrowse-reference.Dockerfile              # Image for the JBrowse loader
├── jbrowse-reference.Dockerfile.dockerignore # Build-context allowlist for that image
└── neo4j/
    ├── dumps/                                # Neo4j .dump files (not committed)
    ├── restore.sh                            # Loads a dump into Neo4j 5
    └── upgrade-legacy.sh                     # Upgrades Neo4j 4.0-4.2 dumps through 4.4
```

## Prerequisites

- Docker Desktop, or another Docker Engine with Compose v2.
- At least one Neo4j dump file in [`neo4j/dumps/`](neo4j/dumps/). Dumps are
  ignored by Git (`*.dump`), so copy them there yourself. The default is
  `neo-4-j-neo4j-Jul-28-2026-15-50-50.dump`.

## Start Neo4j

Run from this `docker/` directory:

```bash
docker compose up -d --wait
```

From the repository root, use `docker compose -f docker/compose.yml up -d --wait`.
The same `-f docker/compose.yml` option works for every command below.

On the first run, this command:

1. Pulls `neo4j:5.26-community` and `neo4j:4.4-community` if they are not
   already present.
2. Runs `neo4j-legacy-upgrade`. It reads the dump's store format. A dump from
   Neo4j 4.0-4.2 is upgraded through Neo4j 4.4. Other dumps pass through unchanged.
3. Runs `neo4j-restore`. It loads the dump into the `neo4j` database and
   migrates it to the Neo4j 5 store format, replacing legacy BTREE indexes.
4. Starts `neo4j` and waits until it answers queries.

The database is stored in the `bento-icdc-local_neo4j-data` volume. Later runs
detect the existing database, skip the restore, and start in seconds.

| Service | Address |
| --- | --- |
| Neo4j Browser | [http://localhost:7475](http://localhost:7475) |
| Neo4j Bolt (from your machine) | `bolt://localhost:7688` |
| Neo4j Bolt (from other containers) | `bolt://neo4j:7687` |
| Username / password | `neo4j` / `demo-password` |

In Neo4j Browser, enter `bolt://localhost:7688` as the connection URL. The
non-default host ports let this database run beside a local Neo4j on `7474` and
`7687`. Ports are bound to `127.0.0.1` only.

Check the restored data:

```bash
docker compose exec neo4j cypher-shell -u neo4j -p demo-password \
  'MATCH (n) RETURN count(n) AS nodes;'
```

Restore output is available with `docker compose logs neo4j-legacy-upgrade neo4j-restore`.

## Configure

Copy [`.env.example`](.env.example) to `.env` in this directory and edit it.
Compose reads `docker/.env` automatically, and Git ignores it. You can also set
the same variables on the command line.

| Variable | Default | Purpose |
| --- | --- | --- |
| `NEO4J_DUMP` | `./neo4j/dumps/neo-4-j-neo4j-Jul-28-2026-15-50-50.dump` | Dump to restore, relative to `docker/` or absolute |
| `NEO4J_PASSWORD` | `demo-password` | Password for the `neo4j` user |
| `NEO4J_FORCE_RESTORE` | `false` | Replace the existing database with `NEO4J_DUMP` |
| `NEO4J_HTTP_PORT` / `NEO4J_BOLT_PORT` | `7475` / `7688` | Neo4j host ports |
| `OPENSEARCH_PORT` / `OPENSEARCH_DASHBOARDS_PORT` | `9202` / `5602` | OpenSearch host ports (`jbrowse` profile) |

`NEO4J_PASSWORD` is applied only when the volume is first created. After that,
use the existing password, or reset the volume as shown below.

## Switch dumps or reload data

Neo4j Community Edition hosts a single user database, so the stack runs one
dump at a time. To replace the current data with another dump, stop Neo4j and
force a restore:

```bash
docker compose stop neo4j
NEO4J_DUMP=./neo4j/dumps/prod-neo4j-May-2-2023-14-32-55.dump \
  NEO4J_FORCE_RESTORE=true docker compose up -d --wait
```

The 2023 prod dump uses the Neo4j 4.1 store format (`AF4.1.a`). It goes
through the 4.4 upgrade automatically, which adds about 15 seconds. Leave
`NEO4J_FORCE_RESTORE` unset afterwards. Otherwise every `up` reloads the dump.

To start over, delete the volumes and start again. This also applies a new
`NEO4J_PASSWORD`:

```bash
docker compose down -v
docker compose up -d --wait
```

## Stop

```bash
docker compose stop    # stop containers, keep everything
docker compose down    # remove containers, keep the database volume
docker compose down -v # remove containers and the database volume
```

## JBrowse reference indexing (optional)

The `jbrowse` profile adds OpenSearch, OpenSearch Dashboards, and a `loader`
that runs [`index_reference.py`](../examples/jbrowse-reference/index_reference.py).
The loader reads Neo4j file records using
[`es_config.icdc.yml`](../examples/jbrowse-reference/es_config.icdc.yml).
It writes reference documents to the index defined in
[`reference_index.icdc.yml`](../examples/jbrowse-reference/reference_index.icdc.yml).
The loader fetches BAM and VCF headers through the configured file service.

With the restored Neo4j running:

```bash
docker compose run --build --rm loader
curl -fsS 'http://127.0.0.1:9202/reference/_search?pretty'
```

`run loader` starts OpenSearch automatically. To start OpenSearch Dashboards at
[http://localhost:5602](http://localhost:5602), run
`docker compose --profile jbrowse up -d --wait`. OpenSearch security is
disabled for local use. If OpenSearch fails a bootstrap check, see the
[OpenSearch Docker instructions](https://docs.opensearch.org/2.19/install-and-configure/install-opensearch/docker/)
for the required `vm.max_map_count` and memory settings.

### Use a different dataset

Copy [`es_config.dump.example.yml`](../examples/jbrowse-reference/es_config.dump.example.yml)
to `es_config.icdc.yml` in a local input directory. Adapt the query to the
restored schema. It must return `uuid`, `study_code`, `file_format`, and
`file_name`. Set the file service URL for those UUIDs. Add your catalog as
`references.yml` and an index definition as `reference_index.icdc.yml`. The
index definition needs one `type: reference` entry with your chosen
`index_name`. Then mount the files over the defaults:

```bash
INPUT=/absolute/path/to/jbrowse-input
docker compose run --build --rm \
  --volume "$INPUT/es_config.icdc.yml:/demo/es_config.icdc.yml:ro" \
  --volume "$INPUT/reference_index.icdc.yml:/demo/reference_index.icdc.yml:ro" \
  --volume "$INPUT/references.yml:/demo/references.yml:ro" \
  loader
```

Query the results at `http://127.0.0.1:9202/<index_name>/_search?pretty`.

### Check a published release wheel

Put the downloaded `icdc_jbrowse_reference-<version>-py3-none-any.whl` by itself
in `release-assets/` at the repository root of the matching tagged checkout.
Then run this from `docker/`:

```bash
docker compose run --build --rm \
  -v "$PWD/../release-assets:/wheels:ro" loader sh -ec '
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

Finish the deployed check in a staging Bento environment using the package's
[Bento integration instructions](../packages/icdc-jbrowse-reference/README.md#use-in-the-bento-loader).

## Troubleshooting

- **`bind: address already in use`**: another process uses a host port. Find
  it with `lsof -nP -iTCP:7475 -sTCP:LISTEN`, or change the port in `.env`.
- **Neo4j stays unhealthy after changing `NEO4J_PASSWORD`**: the volume keeps
  its original password. Use that password, or run `docker compose down -v`.
- **`neo4j-restore` or `neo4j-legacy-upgrade` didn't complete successfully**:
  run `docker compose logs neo4j-legacy-upgrade neo4j-restore`. Check that
  `NEO4J_DUMP` exists and is readable. A missing dump file makes `up` fail with
  a bind-mount error.
- **A force restore fails with `The database is in use`**: stop `neo4j` first.
  The running database is left untouched.
