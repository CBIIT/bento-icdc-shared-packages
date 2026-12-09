# ICDC JBrowse Reference

Collect reference assembly evidence from BAM and VCF headers and index it for
JBrowse. The package picks a deterministic representative per study and file
format, preserves the header evidence, and resolves it against a versioned
reference catalog. A header match does not verify reference sequence identity.

## Check the package without databases

With Python 3.11 or later, run from the repository root.

```bash
python -m pip install -c security/constraints.txt -e packages/icdc-jbrowse-reference
python -m unittest discover -s packages/icdc-jbrowse-reference/tests -v
```

The tests cover representative selection, actual synthetic BAM and VCF files,
catalog mapping, error documents, and remapping with an in-memory search client.
For the Neo4j and OpenSearch smoke test, see the
[Docker example](../../examples/jbrowse-reference/README.md).

## Collect from an existing files index

```bash
icdc-jbrowse-reference es_config.yml --definitions reference_index.yml
```

Use your environment's `Config.es_host`, `Config.jbrowse.file_service_api`
and `Config.jbrowse.reference_catalog_file` or `reference_catalog_url`.
Set `FILE_SERVICE_API` to override the file service endpoint. The endpoint must
return a plain-text HTTPS download URL for each requested UUID. Use a local
catalog or a raw GitHub URL pinned to a full commit for repeatable mapping.
Relative config and definition catalog paths are resolved relative to their YAML
files. The optional `--catalog` flag is relative to the current directory.

A `type: reference` definition requires an `index_name`. Its optional
`source_index` defaults to `files`. The source must contain file documents with
`type: file` and fields `uuid`, `study_code`, `file_name`, `file_format`.
`study_code` can be a string or a list. Supply the deployed reference mapping
in `mapping` when reusing an existing deployment. Use concrete index names.

Pass `--remap-only` to apply a new catalog to stored evidence with no requests
to the file service. Refreshes upsert deterministic study/format IDs and retain
documents for pairs no longer found in the source. The CLI reports per-index
counts and exits nonzero when any selected header could not be read. Check
`mapping_status` and `sequence_verified` as well as the assembly name.

## Collect directly from Neo4j

Install the `[neo4j]` extra and pass `--from-neo4j`. Set `neo4j_uri`,
`neo4j_user`, `neo4j_password`, and optionally `neo4j_database` under `Config`.
Use `NEO4J_PASSWORD` for deployed credentials. Provide a read-only
`Config.jbrowse.neo4j_query` projecting the four fields above as columns or
one `opensearch_data` map. Use an account with read privileges only. Reference
metadata is written directly to the configured OpenSearch target. The Docker
example includes a query and also exercises the existing files-index path.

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
reference index contains original evidence, including program header lines that
may contain internal paths. Apply appropriate index access controls.
