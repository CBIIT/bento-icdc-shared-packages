# ICDC JBrowse Reference

Resolve BAM and VCF header evidence against a reference catalog and index only
the mapping summary for JBrowse. The package samples files whose headers map
to the catalog and combines them into one summary per study and file format;
evidence stays in memory. A header match does not verify
reference sequence identity.

## Check the package without databases

With Python 3.11 or later, run from the repository root.

```bash
python -m pip install -c security/constraints.txt -e packages/icdc-jbrowse-reference
python -m unittest discover -s packages/icdc-jbrowse-reference/tests -v
```

The tests cover per-study file sampling, actual synthetic BAM and VCF files,
catalog mapping, summary-only publication, and error documents with an in-memory search client.
For the Neo4j and OpenSearch smoke test, see the
[local Docker setup](../../docker/README.md#jbrowse-reference-indexing-optional).

## Collect from an existing files index

```bash
icdc-jbrowse-reference es_config.yml --definitions reference_index.yml
```

Use your environment's `Config.es_host`, `Config.jbrowse.file_service_api`
and one catalog setting under `Config.jbrowse`. Settings are checked in this
order: `reference_catalog_file`, `reference_catalog_manifest_url`, then the
legacy direct `reference_catalog_url`.
The standalone indexer rejects a missing catalog. When run through the
dataloader, a missing catalog skips the reference index without blocking other
indexes.
Set `FILE_SERVICE_API` to override the file service endpoint. The endpoint must
return a plain-text HTTPS download URL for each requested UUID.

For deployments, set `reference_catalog_manifest_url` to a stable raw GitHub
manifest such as `.../main/reference-genome-catalog/current.yml`:

```yaml
catalog_release: v1.0.0
catalog_url: https://raw.githubusercontent.com/CBIIT/bento-jbrowse-viewer/refs/heads/ICDC-4322/reference-genome-catalog/references-v1.0.0.yml
```

The loader reads the manifest before indexing and then loads `catalog_url`.
`catalog_url` must be a raw GitHub URL and may point to a branch or a full
commit SHA. Branch URLs follow catalog updates on that branch; use a SHA when
reproducible, immutable catalog contents are required.
Relative config and definition catalog paths are resolved relative to their YAML
files. The optional `--catalog` flag is relative to the current directory.

A `type: reference` definition requires an `index_name`. Its optional
`source_index` defaults to `files`. The source must contain file documents with
`type: file` and fields `uuid`, `study_code`, `file_name`, `file_format`.
`study_code` can be a string or a list. The catalog's top-level
`files_per_study_format` (positive integer, default 5) sets the target number of
matching files per study and format. The loader attempts distinct UUIDs in
ascending order until it reaches the target, exhausts the candidates, or
attempts 30 files, whichever comes first. If the file service times out, the
loader skips the remaining files for that study and format and moves to the next
pair. Unreadable, unmatched, and individually
conflicting files do not count toward the target. Supply the deployed reference mapping
in `mapping` when reusing an existing deployment. Use concrete index names.

Refreshes upsert deterministic study/format IDs and retain documents for pairs
no longer found in the source. The CLI reports per-index counts and exits nonzero
when no attempted file for a study/format could be inspected. Header evidence is held in memory
only. `--remap-only`, the Python `remap_only` argument, and
`reference_remap_only` configuration are retired; rerun collection after catalog changes.

See the [reference summary contract](README.md#reference-summary-contract) for
the six public fields, internal join fields, strict mappings, required migration
from evidence-bearing indexes, and downstream loader/API integration boundaries.

## Collect directly from Neo4j

Install the `[neo4j]` extra and run
[`index_reference.py`](../../examples/jbrowse-reference/index_reference.py).
It reads the adjacent ICDC YAML files and requires an exported `NEO4J_PASSWORD`.
See [connection configuration](README.md#collect-directly-from-neo4j) for
environment overrides. Use a read-only Neo4j account. The example passes rows to
`index_references(documents=...)`; the CLI reads the files index instead.

## Use in the Bento loader

After installing the released wheel in the Bento data-loader environment, switch
the three reference-helper imports in `es_loader.py` to:

```python
from icdc_jbrowse_reference.reference_loader import (
    load_reference_index,
    resolve_file_service_api,
    resolve_reference_catalog,
)
```

Keep the existing `load_reference_index(loader, definition, endpoint, ...)` call.
It uses the search client and authentication configured by Bento. The standalone
CLI uses OpenSearch with optional `OPENSEARCH_USER` and `OPENSEARCH_PASSWORD`.
For AWS-signed Bento deployments, use the existing Bento client through the
adapter. Use staging data with the real file service before rolling out, and
verify that JBrowse can fetch the assembly assets and display a track. The
reference index contains only the summary contract above, never original headers.
