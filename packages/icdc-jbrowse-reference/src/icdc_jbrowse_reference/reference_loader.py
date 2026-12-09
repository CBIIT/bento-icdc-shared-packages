"""Collect representative BAM/VCF reference evidence into its own index."""

import copy
import logging
import os
import shlex
from contextlib import closing
from functools import partial
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit

from .canonical_reference import load_catalog
from .remote_headers import read_bam_header, read_remote_header, read_vcf_header

logger = logging.getLogger(__name__)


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
    """Prefer JBrowse catalog settings, retaining support for flat configs."""
    jbrowse = config.get("jbrowse") or {}
    return (
        jbrowse.get("reference_catalog_file")
        or jbrowse.get("reference_catalog_url")
        or config.get("reference_catalog_file")
        or config.get("reference_catalog_url")
    )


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


def read_reference_evidence(download_url, file_format, file_uuid):
    if file_format not in ("BAM", "VCF"):
        raise ValueError("Unsupported file format")
    remote = urlsplit(str(download_url)).scheme in {"http", "https"}
    if remote:
        if file_format == "BAM":
            return bam_evidence(read_remote_header(download_url, read_bam_header), file_uuid)
        return vcf_evidence(read_remote_header(download_url, read_vcf_header), file_uuid)

    import pysam

    if file_format == "BAM":
        with pysam.AlignmentFile(download_url, "rb", require_index=False) as bam:
            return bam_evidence(bam.header.to_dict(), file_uuid)
    with pysam.VariantFile(download_url, "r") as vcf:
        return vcf_evidence(str(vcf.header), file_uuid)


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
    """Choose a stable UUID per (study, format), ignoring duplicate file rows."""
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
            key = (study, fmt)
            if key not in selected or str(uuid) < selected[key]:
                selected[key] = str(uuid)
    return selected


def build_reference_documents(representatives, resolve_file):
    for (study, fmt), uuid in sorted(representatives.items()):
        doc = {
            "study_code": study,
            "file_format": fmt,
            "reference_seq_evidence": [],
            "inspected_file_uuid": uuid,
        }
        stage = "file_service"
        try:
            location = resolve_file(uuid)
            stage = "header_read"
            doc["reference_seq_evidence"] = read_reference_evidence(location, fmt, uuid)
            doc["status"] = "collected" if doc["reference_seq_evidence"] else "missing"
        except Exception as exc:
            # Never serialize exception messages: they can contain signed URLs.
            doc["status"] = "error"
            doc["error_type"] = type(exc).__name__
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
        else:
            logger.info(
                "Reference inspection: study=%s format=%s status=%s", study, fmt, doc["status"]
            )
        yield quote(study, safe="") + ":" + fmt, doc


CANONICAL_PROPERTIES = {
    "reference_id": {"type": "keyword"},
    "mapping_status": {"type": "keyword"},
    "sequence_verified": {"type": "boolean"},
    "jbrowse_assembly_name": {"type": "keyword"},
    "asset_status": {"type": "keyword"},
    "catalog_commit": {"type": "keyword"},
    "catalog_sha256": {"type": "keyword"},
    "inspected_file_uuid": {"type": "keyword"},
    "reference_assets": {
        "type": "object", "properties": {
            "fasta_file": {"type": "keyword"},
            "fai_file": {"type": "keyword"},
            "gzi_file": {"type": "keyword"},
        },
    },
}


def canonical_fields(doc, catalog):
    result = catalog.map_evidence(doc.get("reference_seq_evidence") or [])
    # Preserve original raw evidence; map only adds separate canonical fields.
    fields = {key: result[key] for key in CANONICAL_PROPERTIES if key in result}
    if doc.get("status") == "error":
        # Access failures do not establish that a default assembly is suitable.
        fields.update(reference_id=None, mapping_status="error", jbrowse_assembly_name=None,
                      reference_assets={}, asset_status="unavailable")
    return fields


FILE_FIELDS = ("study_code", "file_format", "file_name", "uuid")

REFERENCE_PROPERTIES = {
    "study_code": {"type": "keyword"},
    "file_format": {"type": "keyword"},
    "status": {"type": "keyword"},
    "error_type": {"type": "keyword"},
    "reference_seq_evidence": {
        "type": "object",
        "properties": {
            name: {"type": "keyword", "ignore_above": 2048}
            for name in ("source_file_uuid", "source", "key", "value")
        },
    },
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
    client.indices.put_mapping(index=target, body=mapping)


def index_references(
    client, definition, *, catalog_location, file_service_api=None, resolve_file=None,
    documents=None, remap_only=False,
):
    """Collect references from a files index or supplied rows, or remap stored evidence."""
    if not remap_only:
        if resolve_file is not None and file_service_api is not None:
            raise ValueError("Provide either resolve_file or file_service_api")
        if resolve_file is None:
            endpoint = _require_file_service_api(file_service_api)
            resolve_file = partial(get_file_download_url, endpoint=endpoint)
    if not catalog_location:
        raise ValueError("Configure Config.jbrowse.reference_catalog_file or reference_catalog_url")
    catalog = load_catalog(catalog_location)
    target = definition["index_name"]
    source = definition.get("source_index", "files")
    if target == source:
        raise ValueError("Reference target and files source indexes must differ")
    mapping = {"properties": copy.deepcopy({
        **REFERENCE_PROPERTIES, **definition.get("mapping", {}), **CANONICAL_PROPERTIES,
    })}

    if remap_only:
        if not client.indices.exists(index=target):
            raise ValueError("Reference index is missing; collect header evidence first")
        client.indices.refresh(index=target)
        query = {"query": {"match_all": {}}, "seq_no_primary_term": True}
        with closing(scan_index(client, target, query)) as hits:
            updates = [
                (hit, canonical_fields(hit["_source"], catalog)) for hit in hits
            ]
        client.indices.put_mapping(index=target, body=mapping)
        counts = dict.fromkeys(("matched", "defaulted", "conflict", "error"), 0)
        for hit, fields in updates:
            client.index(
                index=target,
                id=hit["_id"],
                body={**hit["_source"], **fields},
                params={
                    "if_seq_no": hit["_seq_no"],
                    "if_primary_term": hit["_primary_term"],
                },
            )
            counts[fields["mapping_status"]] += 1
    else:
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
        for doc_id, doc in build_reference_documents(representatives, resolve_file):
            doc.update(canonical_fields(doc, catalog))
            client.index(index=target, id=doc_id, body=doc)
            counts[doc["status"]] += 1
    client.indices.refresh(index=target)
    return counts


def load_reference_index(loader, definition, endpoint, catalog_location=None, remap_only=False):
    """Bento adapter preserving the original ESLoader call signature."""
    return index_references(
        loader.es_client,
        definition,
        catalog_location=(
            catalog_location or definition.get("reference_catalog_url")
            or definition.get("catalog_file") or definition.get("catalog_url")
        ),
        file_service_api=endpoint,
        remap_only=remap_only,
    )
