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

## Reference summary contract

The reference index has `dynamic: strict`. Its six summary fields are explicitly
mapped as `keyword`:

| Field | Catalog source / meaning |
| --- | --- |
| `reference_assembly` | Selected entry's `assembly.name`, or null |
| `reference_distribution` | Selected entry's `distribution.id`, or null |
| `reference_id` | Selected catalog entry's `id`, or null |
| `mapping_status` | `matched`, `unmatched`, `conflict`, or `error` |
| `browser_support_status` | Entry's explicit `browser_support_status`, or `unknown` |
| `initial_region` | First mapped BAM alignment / first VCF variant span; catalog fallback or null |

`initial_region` may contain a sequence identifier (for example `chr1:1..1000`);
sequence dictionaries and raw headers are never persisted. Browser support is
not inferred from asset presence or catalog verification status. Unmatched
summaries and conflicts have null reference IDs, assemblies and distributions,
and `unknown` browser support. A conflict between accepted files can still
have a file-derived region. Summaries with no accepted files have null regions.

The loader never guesses an assembly from the catalog's `default_reference` or
assigns a reference to unmatched records. The `unresolved_references` section of
the [example catalog](../../examples/jbrowse-reference/references.yml) is for the
backend or frontend to use at request time; the loader does not use or index it.
Remove any `reference_overrides` from index definitions and handle verified
study-specific assignments at request time.

Internal fields `study_code` and normalized `file_format` identify the join
group; `inspected_file_uuid` lists only files whose header evidence maps to a
single catalog reference. Evidence from those files is combined, so incompatible
matches across files give `mapping_status: conflict`. `status` is `error` when
every attempt fails to read, `missing` when at least one file is readable but
none matches, and `collected` when at least one file matches. `error_type` records
the first read or file-service failure, if any. No raw evidence, asset bundles, catalog hashes,
or sequence-verification fields are published.

Existing evidence-bearing indexes must be replaced with a new empty index and
rebuilt; changing a mapping cannot remove old fields or old document contents.
The writer rejects legacy mapping definitions and indexes with out-of-contract
mapped fields. Point `index_name` at the new index, collect and verify it, then
switch consumers using the downstream deployment process. No index is deleted
automatically.

This package publishes one result per `(study_code, file_format)`, not per file.
Consumers can join the compact summary to files at request time without
duplicating it across file documents. The join, unresolved-reference handling,
and presentation are outside this package.

### Initial region and fallback

The reader inspects each attempted file's header and then its first mapped BAM
alignment (skipping unmapped records) or first VCF variant. The region from the
first matching file, in UUID order, that has a record is used. It saves a single
1-based inclusive location string, such as `chr1:101..150`. BAM spans follow the
CIGAR's reference-consuming operations; VCF spans use `POS` and the REF allele's
length, not the structural-variant `END` field.

If there is no mapped alignment or variant, use the matched catalog entry's
explicit `initial_region` as the default. If that entry has no default, or no
reference is matched, save null and let consumers select a display fallback.
No chromosome or assembly is invented. File-derived regions take precedence over
catalog defaults.

Local and remote files use the same parsers; plain and gzip/BGZF-compressed VCF
and BGZF BAM are supported without requiring an index. Remote responses close as
soon as the first usable record is found. Header/dictionary reading and subsequent
record scanning are bounded to 32 MiB each; malformed/truncated data and scan-limit
failures are reported as inspection errors, not treated as empty files.

## Collect directly from Neo4j

Install the `[neo4j]` extra and run
[`index_reference.py`](../../examples/jbrowse-reference/index_reference.py).
It reads `es_config.icdc.yml` and `reference_index.icdc.yml` beside the script.
Export `NEO4J_PASSWORD`; YAML is not automatically exported into the environment.
`NEO4J_URI`, `NEO4J_USER`, `OPENSEARCH_URL`, and `FILE_SERVICE_API` override
the corresponding YAML values. Set both `OPENSEARCH_USER` and
`OPENSEARCH_PASSWORD` when search authentication is required. The configured
query must return `uuid`, `study_code`, `file_format`, and `file_name`.
Use an account with read privileges only. The example passes the rows to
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
