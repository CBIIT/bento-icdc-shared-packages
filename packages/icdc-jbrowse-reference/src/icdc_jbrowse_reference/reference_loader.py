"""Publish a reference summary for sampled BAM and VCF files per study and format.

Candidate file metadata comes from the files index or from the calling app.
Header evidence stays in memory while the catalog resolves the reference.
OpenSearch receives the summary fields, including an initial browser region
when one is available.
"""

import copy
import logging
import os
import shlex
from contextlib import closing
from functools import partial
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit

from .canonical_reference import load_catalog, resolve_catalog_manifest
from .remote_headers import (
    read_bam_metadata,
    read_header_stream,
    read_remote_header,
    read_vcf_metadata,
)

logger = logging.getLogger(__name__)

MAX_FILE_ATTEMPTS = 30


def _is_timeout(exc):
    """Match builtin and requests timeouts without importing requests here."""
    return isinstance(exc, TimeoutError) or any(
        cls.__name__.endswith("Timeout") for cls in type(exc).__mro__
    )


def _require_file_service_api(endpoint):
    """Reject missing or blank API configuration before any external work."""
    if not isinstance(endpoint, str) or not endpoint.strip():
        raise ValueError(
            "File service API is required. Set the FILE_SERVICE_API "
            "environment variable or Config.jbrowse.file_service_api "
            "in es_config.yml."
        )
    return endpoint.strip()


def resolve_file_service_api(config):
    """Resolve the file API from the environment or YAML configuration."""
    jbrowse = config.get("jbrowse") or {}
    endpoint = (
        os.environ.get("FILE_SERVICE_API")
        or jbrowse.get("file_service_api")
        or config.get("file_service_api")
    )

    return _require_file_service_api(endpoint)


def resolve_reference_catalog(config):
    """Return a configured catalog location, or None if no catalog is configured."""
    jbrowse = config.get("jbrowse") or {}
    for settings in (jbrowse, config):
        if location := _catalog_setting(settings.get("reference_catalog_file")):
            return location
        if manifest := _catalog_setting(settings.get("reference_catalog_manifest_url")):
            return resolve_catalog_manifest(manifest)
        if location := _catalog_setting(settings.get("reference_catalog_url")):
            return location
    return None


def _catalog_setting(location):
    return location.strip() if isinstance(location, str) else location


def reference_catalog_from_definition(definition):
    """Return the definition's catalog location, including legacy aliases."""
    for key in ("reference_catalog_url", "catalog_file", "catalog_url"):
        location = _catalog_setting(definition.get(key))
        if location:
            return location
    return None


def get_file_download_url(file_uuid, endpoint):
    endpoint = _require_file_service_api(endpoint)
    import requests

    with requests.get(
        endpoint.rstrip("/") + "/" + quote(str(file_uuid), safe=""),
        timeout=(10, 30),
    ) as response:
        response.raise_for_status()
        location = response.text.strip()
    parsed = urlsplit(location)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("File API did not return an HTTPS download URL")
    return location


def bam_evidence(header, file_uuid):
    """Preserve evidence, without guessing an assembly from a path."""
    evidence = []

    def add(source, key, value):
        item = {
            "source_file_uuid": file_uuid,
            "source": source,
            "key": key,
            "value": str(value).strip(),
        }
        if item["value"] and item not in evidence:
            evidence.append(item)

    for entry in header.get("SQ", []):
        for key in ("AS", "UR"):
            if entry.get(key):
                add("@SQ", key, entry[key])

    # Preserve every program record, not just STAR reference arguments.
    # Each entry includes ID/PN/VN/PP/CL and any other recorded tags.
    for program in header.get("PG", []):
        line = "@PG\t" + "\t".join(
            str(key) + ":" + str(value) for key, value in program.items()
        )
        add("@PG", "header_line", line)

    commands = [("@CO", text) for text in header.get("CO", [])]
    commands.extend(
        ("@PG.CL", program["CL"])
        for program in header.get("PG", [])
        if program.get("CL")
    )
    for source, command in commands:
        if "--genomeDir" not in command:
            continue
        try:
            tokens = shlex.split(command)
        except ValueError:
            # Keep the full @PG record even if its command cannot be tokenized.
            continue
        for position, token in enumerate(tokens):
            if token == "--genomeDir":
                if position + 1 >= len(tokens) or tokens[position + 1].startswith("--"):
                    continue
                add(source, "--genomeDir", tokens[position + 1])
            elif token.startswith("--genomeDir="):
                value = token.split("=", 1)[1]
                if not value:
                    continue
                add(source, "--genomeDir", value)
    return evidence


def vcf_evidence(header_text, file_uuid):
    """Read explicit ##reference and ##contig assembly metadata only."""
    evidence = []

    def add(source, key, value):
        item = {
            "source_file_uuid": file_uuid,
            "source": source,
            "key": key,
            "value": value,
        }
        if value and item not in evidence:
            evidence.append(item)

    for line in header_text.splitlines():
        if line.startswith("##reference="):
            add("##reference", "reference", line.split("=", 1)[1].strip())
        elif line.startswith("##contig=<") and line.endswith(">"):
            # Split outside quoted values (e.g. species="Canis, lupus").
            lexer = shlex.shlex(line[len("##contig=<"):-1], posix=True)
            lexer.whitespace = ","
            lexer.whitespace_split = True
            lexer.commenters = ""
            for field in lexer:
                key, separator, value = field.partition("=")
                if separator and key.strip() == "assembly":
                    add("##contig", "assembly", value.strip())
    return evidence


def read_reference_metadata(download_url, file_format, file_uuid):
    """Return transient assembly evidence and one 1-based inclusive record location."""
    if file_format not in ("BAM", "VCF"):
        raise ValueError("Unsupported file format")
    reader = read_bam_metadata if file_format == "BAM" else read_vcf_metadata
    if urlsplit(str(download_url)).scheme in {"http", "https"}:
        header, region = read_remote_header(download_url, reader)
    else:
        with open(download_url, "rb") as stream:
            header, region = read_header_stream(stream, reader)
    evidence = bam_evidence if file_format == "BAM" else vcf_evidence
    return evidence(header, file_uuid), region

def file_format(doc):
    name = str(doc.get("file_name") or "").lower()
    if name.endswith((".bai", ".csi", ".tbi")):
        return None
    value = str(doc.get("file_format") or "").strip().upper()
    if value == "BAM" or name.endswith(".bam"):
        return "BAM"
    if value in ("VCF", "VCF.GZ") or name.endswith((".vcf", ".vcf.gz", ".vcf.bgz")):
        return "VCF"
    return None


def select_representatives(documents):
    """Choose up to MAX_FILE_ATTEMPTS distinct candidate UUIDs per (study, format)."""
    selected = {}
    for doc in documents:
        fmt = file_format(doc)
        uuid = doc.get("uuid")
        studies = doc.get("study_code")
        if not fmt or not uuid or not studies:
            continue
        if isinstance(studies, str):
            studies = [studies]
        if not isinstance(studies, (list, tuple)):
            continue
        for study in studies:
            if not isinstance(study, str) or not study.strip():
                continue
            selected.setdefault((study, fmt), set()).add(str(uuid))
    return {key: sorted(uuids)[:MAX_FILE_ATTEMPTS] for key, uuids in selected.items()}


def build_reference_documents(representatives, resolve_file, catalog):
    """Combine only individually matched files into each (study, format) summary."""
    for (study, fmt), uuids in sorted(representatives.items()):
        if isinstance(uuids, str):
            uuids = [uuids]
        doc = {
            "study_code": study,
            "file_format": fmt,
            "reference_seq_evidence": [],
            "inspected_file_uuid": [],
            "initial_region": None,
        }
        errors = []
        attempts = 0
        for uuid in uuids:
            attempts += 1
            stage = "file_service"
            try:
                location = resolve_file(uuid)
                stage = "header_read"
                evidence, region = read_reference_metadata(location, fmt, uuid)
            except Exception as exc:
                # Never serialize exception messages: they can contain signed URLs.
                errors.append(type(exc).__name__)
                if isinstance(exc, HTTPError):
                    http_status = exc.code
                    exc.close()
                else:
                    http_status = getattr(getattr(exc, "response", None), "status_code", None)
                logger.warning(
                    "Reference inspection failed: study=%s format=%s UUID=%s stage=%s "
                    "error=%s http_status=%s",
                    study, fmt, uuid, stage, type(exc).__name__,
                    http_status if isinstance(http_status, int) else "-",
                )
                if stage == "file_service" and _is_timeout(exc):
                    logger.warning(
                        "File service timed out; skipping remaining files: study=%s format=%s",
                        study, fmt,
                    )
                    break
                continue
            mapping_status = catalog.map_evidence(evidence)["mapping_status"]
            if mapping_status != "matched":
                logger.debug(
                    "Reference sample skipped: study=%s format=%s UUID=%s mapping_status=%s",
                    study, fmt, uuid, mapping_status,
                )
                continue
            doc["inspected_file_uuid"].append(uuid)
            doc["reference_seq_evidence"].extend(evidence)
            doc["initial_region"] = doc["initial_region"] or region
            if len(doc["inspected_file_uuid"]) == catalog.files_per_study_format:
                break

        if attempts > 0 and len(errors) == attempts:
            doc["status"] = "error"
        else:
            doc["status"] = "collected" if doc["inspected_file_uuid"] else "missing"
        if errors:
            # Partial failures still publish a summary from the matched files.
            doc["error_type"] = errors[0]
        logger.info(
            "Reference inspection: study=%s format=%s attempted=%d matched=%d failed=%d status=%s",
            study, fmt, attempts, len(doc["inspected_file_uuid"]), len(errors), doc["status"],
        )
        yield quote(study, safe="") + ":" + fmt, doc


CANONICAL_PROPERTIES = {
    "reference_assembly": {"type": "keyword"},
    "reference_distribution": {"type": "keyword"},
    "reference_id": {"type": "keyword"},
    "mapping_status": {"type": "keyword"},
    "browser_support_status": {"type": "keyword"},
    "initial_region": {"type": "keyword"},
}


def canonical_fields(doc, catalog):
    if doc.get("status") == "error":
        return catalog.summary(None, "error")
    fields = catalog.map_evidence(doc.get("reference_seq_evidence") or [])
    fields["initial_region"] = doc.get("initial_region") or fields["initial_region"]
    return fields


FILE_FIELDS = ("study_code", "file_format", "file_name", "uuid")

REFERENCE_PROPERTIES = {
    "study_code": {"type": "keyword"},
    "file_format": {"type": "keyword"},
    "status": {"type": "keyword"},
    "error_type": {"type": "keyword"},
    "inspected_file_uuid": {"type": "keyword"},
}


def scan_index(client, index, query):
    """Stream OpenSearch hits using the APIs shared with the legacy ES client."""
    response = client.search(index=index, body={"sort": ["_doc"], **query}, scroll="2m")
    scroll_id = response.get("_scroll_id")
    try:
        while True:
            if response.get("timed_out") or response.get("_shards", {}).get("failed"):
                raise RuntimeError(f"Search returned partial results for {index}")
            hits = response["hits"]["hits"]
            if not hits:
                return
            if not scroll_id:
                raise RuntimeError(f"Missing scroll ID for {index}")
            yield from hits
            response = client.scroll(body={"scroll_id": scroll_id, "scroll": "2m"})
            scroll_id = response.get("_scroll_id") or scroll_id
    finally:
        if scroll_id:
            client.clear_scroll(body={"scroll_id": [scroll_id]})


def _ensure_mapping(client, target, mapping):
    if not client.indices.exists(index=target):
        try:
            client.indices.create(
                index=target,
                body={"settings": {"number_of_shards": 1}, "mappings": mapping},
            )
            return
        except Exception as exc:
            # Both supported client families expose the server error code here.
            if getattr(exc, "error", None) != "resource_already_exists_exception":
                raise
    for existing in client.indices.get_mapping(index=target).values():
        properties = existing["mappings"].get("properties", {})
        if set(properties) - set(mapping["properties"]):
            raise ValueError(
                "Reference index contains fields outside the summary contract; "
                "use a new empty index and rebuild it"
            )
    client.indices.put_mapping(index=target, body=mapping)


def index_references(
    client, definition, *, catalog_location, file_service_api=None, resolve_file=None,
    documents=None,
):
    """Collect summaries from a files index or supplied rows; keep evidence in memory."""
    if definition.get("reference_overrides", []) != []:
        raise ValueError(
            "reference_overrides is retired; remove it from the index definition "
            "and resolve reference overrides at request time"
        )
    if resolve_file is not None and file_service_api is not None:
        raise ValueError("Provide either resolve_file or file_service_api")
    if resolve_file is None:
        endpoint = _require_file_service_api(file_service_api)
        resolve_file = partial(get_file_download_url, endpoint=endpoint)
    catalog_location = _catalog_setting(catalog_location)
    if not catalog_location:
        raise ValueError(
            "Configure a JBrowse reference catalog with reference_catalog_manifest_url, "
            "reference_catalog_url, or reference_catalog_file"
        )
    catalog = load_catalog(catalog_location)
    target = definition["index_name"]
    source = definition.get("source_index", "files")
    if target == source:
        raise ValueError("Reference target and files source indexes must differ")
    properties = {**REFERENCE_PROPERTIES, **CANONICAL_PROPERTIES}
    for key, value in definition.get("mapping", {}).items():
        if key not in properties or value != properties[key]:
            raise ValueError(f"Unsupported reference summary mapping: {key}")
    mapping = {"dynamic": "strict", "properties": copy.deepcopy(properties)}

    if documents is None:
        if not client.indices.exists(index=source):
            raise ValueError("Source files index is missing; load it first")
        client.indices.refresh(index=source)
        query = {"query": {"term": {"type": "file"}}, "_source": list(FILE_FIELDS)}
        with closing(scan_index(client, source, query)) as hits:
            representatives = select_representatives(hit["_source"] for hit in hits)
    else:
        representatives = select_representatives(documents)
    if not representatives:
        raise ValueError("No BAM/VCF representatives found in file metadata")

    _ensure_mapping(client, target, mapping)
    counts = dict.fromkeys(("collected", "missing", "error"), 0)
    for doc_id, doc in build_reference_documents(representatives, resolve_file, catalog):
        doc.update(canonical_fields(doc, catalog))
        summary = {key: value for key, value in doc.items() if key in properties}
        client.index(index=target, id=doc_id, body=summary)
        counts[doc["status"]] += 1
    client.indices.refresh(index=target)
    return counts


def load_reference_index(loader, definition, endpoint, catalog_location=None):
    """Bento adapter preserving the original ESLoader call signature."""
    return index_references(
        loader.es_client,
        definition,
        catalog_location=(
            _catalog_setting(catalog_location) or reference_catalog_from_definition(definition)
        ),
        file_service_api=endpoint,
    )
