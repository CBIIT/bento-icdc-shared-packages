# Local development with Docker

Docker Compose setup for running ICDC services locally. It runs Neo4j 4.4.5
to match production and restores it automatically from a dump. An optional profile
adds OpenSearch and the JBrowse reference indexing loader.
The `backend` profile builds the backend submodule and the dataloader,
loads OpenSearch indexes from Neo4j, and then starts the backend.

```text
docker/
├── compose.yml                               # All local services
├── .env.example                              # Settings to copy into .env
├── backend.Dockerfile                        # Local backend build and Tomcat runtime
├── backend.Dockerfile.dockerignore            # Backend-only build context
├── dataloader.Dockerfile                      # ES loader, backend index YAML, and model
├── dataloader.Dockerfile.dockerignore          # Dataloader build-context allowlist
├── run-dataloader.py                          # Environment-to-YAML startup adapter
├── jbrowse-reference.Dockerfile              # Image for the JBrowse loader
├── jbrowse-reference.Dockerfile.dockerignore # Build-context allowlist for that image
└── neo4j/
    ├── dumps/                                # Neo4j .dump files (not committed)
    └── restore.sh                            # Loads a dump into Neo4j 4.4.5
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

1. Pulls `neo4j:4.4.5-community` if it is not already present.
2. Runs `neo4j-restore` to load the selected dump into the `neo4j` database.
3. Starts Neo4j with store upgrades enabled for older dumps and waits until
   it answers queries.

The database is stored in `bento-icdc-local_neo4j-4-4-5-data`. Later runs
reuse that volume and skip the restore. An existing Neo4j 5 volume
(`bento-icdc-local_neo4j-data`) is left untouched: Neo4j 4.4.5 cannot open
the Neo4j 5 store, so the first run with this configuration uses the original
dump, not the contents of the old volume.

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

Restore and store upgrade output is available with `docker compose logs neo4j-restore neo4j`.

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
| `BACKEND_PORT` | `8080` | Backend host port (`backend` profile) |
| `BACKEND_HEAP` | `1024m` | Backend JVM maximum heap |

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

The 2023 prod dump uses the Neo4j 4.1 store format (`AF4.1.a`). Neo4j upgrades
it to the 4.4 store format at startup. Leave `NEO4J_FORCE_RESTORE` unset
afterwards. Otherwise every `up` reloads the dump.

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

## Backend (optional)

The backend is a Git submodule at
[`apps/bento-icdc-backend/`](../apps/bento-icdc-backend/), pinned to a commit on
the `ICDC-4322` branch of `CBIIT/bento-icdc-backend`. Docker builds from that
checkout. Initialize it, including its nested `bento-backend-core` submodule,
before the first build:

```bash
# From the repository root (or clone with --recurse-submodules):
git submodule update --init --recursive apps/bento-icdc-backend
```

The dataloader uses the same checkout for its
`src/main/resources/yaml/es_indices_icdc.yml`, so API and index definitions
stay aligned. To build a different source, set `BACKEND_SOURCE` in `.env` to a
local path or a Git URL with a `#branch` suffix (quote the URL in the file).
This profile requires Docker BuildKit and Compose v2.17 or newer.

Start the backend from this `docker/` directory:

```bash
docker compose --profile backend up --build -d --wait
curl -fsS http://localhost:8080/ping
# Expected: pong
```

This builds the backend using Maven and Java 17, deploys the WAR in Tomcat,
and runs these steps in dependency order:

1. Restore Neo4j (only when needed) and wait for Neo4j and OpenSearch health checks.
2. Run the `ICDC-4322` branch of `CBIIT/icdc-dataloader` once to load indexes.
3. Start the backend only after the dataloader exits successfully.

The dataloader's successful `Exited (0)` state is expected. Its logged index
errors cause a nonzero exit and block backend startup; inspect them with
`docker compose logs dataloader`. Index loading recreates indexes, so bringing
the whole profile up again may reindex the data. This is local-development
behavior, not a production migration mechanism.

Authentication, Redis caching, and AWS request signing are disabled for local development.
Only localhost can access the published backend port. Do not use these settings
for a public deployment.

To change the backend, commit in the submodule, push its branch, then record the
new commit in this repository:

```bash
cd apps/bento-icdc-backend
git switch ICDC-4322
# edit, commit, then:
git push origin ICDC-4322
cd ../..
git add apps/bento-icdc-backend
git commit -m "Update backend submodule"
```

To pull the latest commit of the tracked branch instead, run
`git submodule update --remote apps/bento-icdc-backend`. The build skips Maven
tests; run `mvn test` in the submodule with Java 17 and Maven. Docker builds
the working tree, so uncommitted edits are included. After editing, rebuild
from this `docker/` directory:

```bash
docker compose up --build -d --wait backend
docker compose logs -f backend
```

There is no automatic source reload. Maven downloads are cached between image
builds. `/ping` checks application liveness. To rebuild just the backend without
rerunning dependencies, add `--no-deps` to that command.

### Dataloader inputs and environment

The dataloader image includes:

- The selected dataloader branch and its pinned `bento-common` submodule.
- The selected backend's index YAML, not a separate copied index definition.
- `icdc-model.yml` and `icdc-model-props.yml` from `CBIIT/icdc-model-tool` at
  `e26839bf19507bac24e1d97e1efe30611bca8462`, plus the dataloader's
  `config/props-icdc.yml`. Both model files and the property config are required
  to populate the model indexes.
- This workspace's JBrowse reference package, installed over the dataloader's
  older pinned package to retain current manifest resolution and sampling.

No model or config paths from the host are needed. Override `DATALOADER_SOURCE`
or `MODEL_SOURCE` in `.env` to select another Git ref or local checkout, just as
with `BACKEND_SOURCE`. Initialize submodules before using a local checkout.

The startup adapter generates a temporary `Config` YAML for `es_loader.py`:

| Container environment | YAML setting |
| --- | --- |
| `NEO4J_URI=neo4j://neo4j:7687` | `Config.neo4j_uri` |
| `NEO4J_USER=neo4j` | `Config.neo4j_user` |
| `NEO4J_PASSWORD` (from `.env`, default `demo-password`) | `Config.neo4j_password` |
| `ES_HOST=http://opensearch:9200` | `Config.es_host` |
| `FILE_SERVICE_API` (override in `.env`) | `Config.jbrowse.file_service_api` |
| `REFERENCE_CATALOG_MANIFEST_URL` (default: ICDC-4322 `current.yml`) | `Config.jbrowse.reference_catalog_manifest_url` |

Container connections use service names and internal ports, not `localhost`
or host port `9202`. The adapter explicitly skips `about_file` indexes because
no about-page YAML is configured. It loads all other definitions from the
backend YAML; the `external` type creates an index but does not retrieve external
data. If a `reference` definition is present, the adapter resolves the same
`current.yml` manifest used by the JBrowse example and passes its pinned
`catalog_url` as `Config.jbrowse.reference_catalog_url` to `es_loader.py`.
If there is no `reference` definition, use the separate JBrowse loader below.

To rebuild and reload the indexes after changing the data or loader source:

```bash
docker compose run --build --rm dataloader
curl -fsS 'http://localhost:9202/_cat/indices?v'
```

This is destructive to the indexes managed by `es_loader.py`; it does not
delete the Neo4j database. Avoid concurrent dataloader runs.

To load the JBrowse reference summaries separately:

```bash
docker compose run --build --rm loader
```

That loader only populates the reference summary index, not the general search
indexes. The metadata API feature still needs to be implemented in the backend.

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
- **`neo4j-restore` didn't complete successfully**: run
  `docker compose logs neo4j-restore`. Check that `NEO4J_DUMP` exists, is
  readable, and comes from a compatible Neo4j version. A missing dump file
  makes `up` fail with a bind-mount error.
- **A force restore fails with `The database is in use`**: stop `neo4j` first.
  The running database is left untouched.
