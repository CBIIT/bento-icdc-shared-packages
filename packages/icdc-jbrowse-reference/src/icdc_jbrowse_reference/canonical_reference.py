"""Canonical reference mapping from filename-based YAML catalogs."""

import copy
import hashlib
import re
import shlex
from itertools import pairwise
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

import yaml


class CatalogError(ValueError):
    pass


class MissingCatalogError(CatalogError):
    """A manifest did not supply a catalog location."""


def alias_signature(alias):
    return re.sub(r"[\s._-]+", "", alias.casefold())


def alias_pattern(alias):
    # Whitespace/dot/underscore/hyphen variations are approved for matching.
    parts = re.findall(r"[A-Za-z]+|\d+", alias)
    if not parts:
        raise CatalogError("Alias must contain letters or digits")
    pattern = re.escape(parts[0])
    for previous, part in pairwise(parts):
        separator = r"[\s._-]+" if previous.isdigit() and part.isdigit() else r"[\s._-]*"
        pattern += separator + re.escape(part)
    # Handle approved can fam / cam fam / c fam spacing too.
    pattern = pattern.replace("CanFam", r"Can[\s_-]*Fam").replace("canFam", r"can[\s_-]*Fam")
    pattern = pattern.replace("camFam", r"cam[\s_-]*Fam").replace("Cfam", r"C[\s_-]*fam")
    return re.compile(r"(?<![A-Za-z0-9])" + pattern + r"(?![A-Za-z0-9]|\.\d)", re.I)


def validate(data):
    if not isinstance(data, dict) or data.get("catalog_version") != 1:
        raise CatalogError("catalog_version must be 1")
    refs = data.get("references")
    if not isinstance(refs, list) or not refs:
        raise CatalogError("references must be a nonempty list")
    ids = set()
    aliases = {}
    for ref in refs:
        if not isinstance(ref, dict):
            raise CatalogError("Each reference must be an object")
        ident = ref.get("id")
        if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", ident):
            raise CatalogError(
                "Invalid reference ID. Use letters, digits, dots, underscores and hyphens"
            )
        if ident in ids:
            raise CatalogError("Duplicate reference ID: " + ident)
        ids.add(ident)
        terms = ref.get("aliases")
        if not isinstance(terms, list) or not terms:
            raise CatalogError("aliases must be a nonempty list: " + ident)
        for alias in terms:
            if (
                not isinstance(alias, str) or not alias.strip()
                or not re.fullmatch(r"[A-Za-z0-9 ._-]+", alias)
            ):
                raise CatalogError("Aliases must be plain names, not regexes or paths")
            signature = alias_signature(alias)
            if signature in aliases and aliases[signature] != ident:
                raise CatalogError("Alias assigned to multiple references: " + alias)
            aliases[signature] = ident
            alias_pattern(alias)
        assets = ref.get("assets", {})
        if not isinstance(assets, dict):
            raise CatalogError("assets must be an object")
        for key, uri in assets.items():
            if key not in {"fasta_file", "fai_file", "gzi_file"}:
                raise CatalogError("Unknown asset key: " + key)
            if uri is not None:
                if not isinstance(uri, str):
                    raise CatalogError("Asset URI must be a string or null")
                if (
                    not uri or uri != Path(uri).name or uri in {".", ".."}
                    or any(char in uri for char in ("/", '\\', ":", "?", "#"))
                ):
                    raise CatalogError("Reference assets must be filenames, without paths or URLs")
        name = ref.get("jbrowse_assembly_name", ident)
        if not isinstance(name, str) or not name.strip():
            raise CatalogError(
                "jbrowse_assembly_name must be a nonempty string: " + ident
            )
        for section, key in (("assembly", "name"), ("distribution", "id")):
            value = ref.get(section, {})
            if not isinstance(value, dict):
                raise CatalogError(f"{section} must be an object: {ident}")
            field = value.get(key)
            if field is not None and (not isinstance(field, str) or not field.strip()):
                raise CatalogError(f"{section}.{key} must be a nonempty string: {ident}")
        for key in ("browser_support_status", "initial_region"):
            field = ref.get(key)
            if field is not None and (not isinstance(field, str) or not field.strip()):
                raise CatalogError(f"{key} must be a nonempty string or null: {ident}")
    limit = data.get("files_per_study_format", 5)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise CatalogError("files_per_study_format must be a positive integer")
    if data.get("default_reference") not in ids:
        raise CatalogError("default_reference must identify a catalog reference")
    parents = {ref["id"]: ref.get("base_reference") for ref in refs}
    for ident in ids:
        visited = {ident}
        parent = parents[ident]
        while parent:
            if parent not in ids or parent in visited:
                raise CatalogError("Unknown or cyclic base_reference: " + str(parent))
            visited.add(parent)
            parent = parents[parent]
    return data


def compact_value(value):
    # Keep exact filename/index name/version/modifiers, but discard host directories.
    value = str(value).strip().strip('"\'')
    return value.rstrip("/").rsplit("/", 1)[-1]


def candidate_values(evidence):
    """Extract reference-bearing values, excluding unrelated program options."""
    for entry in evidence:
        if not isinstance(entry, dict):
            continue
        value = entry.get("value")
        if not isinstance(value, str) or not value.strip():
            continue
        if entry.get("key") != "header_line":
            if entry.get("key") in {
                "AS", "UR", "reference", "assembly", "--genomeDir",
                "--ht-reference", "--reference", "reference_argument",
            }:
                yield {**entry, "value": compact_value(value)}
            continue
        fields = dict(part.split(":", 1) for part in value.split("\t")[1:] if ":" in part)
        command = fields.get("CL", "")
        try:
            # posix=False preserves the literal backslash-t sequences in BWA read groups.
            tokens = [token.strip('"\'') for token in shlex.split(command, posix=False)]
        except ValueError:
            continue
        program = " ".join((
            fields.get("PN", ""), fields.get("ID", ""), tokens[0] if tokens else "",
        )).lower()
        arguments = {"--ht-reference", "--genomeDir", "--reference"}
        if "sentieon" in program or "dragen" in program:
            arguments.add("-r")
        if "walt" in program:
            arguments.add("-i")
        extracted = []
        for pos, token in enumerate(tokens):
            key, equals, value = token.partition("=")
            if equals and key in arguments | {"REFERENCE_SEQUENCE"} and value:
                extracted.append((key, value))
            elif (
                token in arguments and pos + 1 < len(tokens)
                and not tokens[pos + 1].startswith("-")
            ):
                extracted.append((token, tokens[pos + 1]))
        # Supported BWA subcommands: find the first positional reference/index.
        bwa = next((i for i, token in enumerate(tokens) if token.rsplit("/", 1)[-1] == "bwa"), None)
        if bwa is not None and bwa + 1 < len(tokens):
            subcommand = tokens[bwa + 1]
            if subcommand in {"mem", "sampe", "samse", "aln"}:
                value_options = {
                    "-R", "-t", "-K", "-k", "-w", "-d", "-r", "-c", "-D", "-W",
                    "-m", "-A", "-B", "-O", "-E", "-L", "-U", "-T", "-h", "-I",
                    "-H", "-o", "-n", "-N", "-a", "-f",
                }
                flags = {"-M", "-P", "-S", "-C", "-V", "-Y", "-p"}
                position = bwa + 2
                while position < len(tokens):
                    token = tokens[position]
                    if token == "-a" and subcommand == "mem":
                        position += 1
                    elif token in value_options:
                        position += 2
                    elif token in flags:
                        position += 1
                    elif re.match(r"^-[tKwkrAdBOELUTchInm]\S+", token):
                        position += 1
                    elif token.startswith("-"):
                        break  # Unknown option: do not guess the following positional value.
                    else:
                        extracted.append(("reference_argument", token))
                        break
        for key, value in extracted:
            yield {
                "source_file_uuid": entry.get("source_file_uuid"),
                "source": "@CO" if entry.get("source") == "@CO" else "@PG.CL",
                "key": key, "value": compact_value(value),
            }


class Catalog:
    def __init__(self, data, commit=None, digest=None):
        self.data = copy.deepcopy(validate(data))
        self.references = {item["id"]: item for item in self.data["references"]}
        self.files_per_study_format = self.data.get("files_per_study_format", 5)
        self.commit = commit
        self.digest = digest or hashlib.sha256(
            yaml.safe_dump(data, sort_keys=True).encode()
        ).hexdigest()
        self.rules = [
            (ident, alias, alias_pattern(alias))
            for ident, ref in self.references.items() for alias in ref["aliases"]
        ]

    def map_evidence(self, evidence):
        values = list(candidate_values(evidence))
        matches = []
        for entry in values:
            found = [
                (ident, alias) for ident, alias, pattern in self.rules
                if pattern.search(entry["value"])
            ]
            if found:
                # Prefer specific aliases within one value; inspect all other values for conflict.
                longest = max(len(alias_signature(alias)) for _, alias in found)
                for ident, alias in found:
                    if len(alias_signature(alias)) == longest:
                        item = {**entry, "reference_id": ident, "matched_alias": alias}
                        keys = ("source_file_uuid", "source", "key", "value", "reference_id")
                        if not any(
                            all(existing.get(key) == item.get(key) for key in keys)
                            for existing in matches
                        ):
                            matches.append(item)
        ids = {item["reference_id"] for item in matches}
        # A custom bundle and its base assembly are compatible clues; retain the bundle.
        for ident in list(ids):
            parent = self.references[ident].get("base_reference")
            while parent:
                ids.discard(parent)
                parent = self.references[parent].get("base_reference")
        status = "matched" if len(ids) == 1 else "conflict" if ids else "unmatched"
        ident = next(iter(ids)) if len(ids) == 1 else None
        return self.summary(ident, status)

    def summary(self, ident, status):
        ref = self.references.get(ident, {})
        return {
            "reference_assembly": ref.get("assembly", {}).get("name"),
            "reference_distribution": ref.get("distribution", {}).get("id"),
            "reference_id": ident,
            "mapping_status": status,
            "browser_support_status": ref.get("browser_support_status") or "unknown",
            "initial_region": ref.get("initial_region"),
        }


def _raw_github_ref(location):
    parts = urlsplit(str(location))
    path = parts.path.strip("/").split("/")
    if parts.scheme != "https" or parts.netloc != "raw.githubusercontent.com" or len(path) < 4:
        raise CatalogError("Use a raw.githubusercontent.com catalog URL")
    if parts.query or parts.fragment:
        raise CatalogError("Use the public token-free URL without query parameters")
    if path[2:4] == ["refs", "heads"]:
        if len(path) < 6:
            raise CatalogError("Raw URL is missing branch or file path")
        ref = path[4]
    else:
        ref = path[2]
    if not ref:
        raise CatalogError("Catalog URL must include a branch or commit SHA")
    return ref.lower() if re.fullmatch(r"[0-9a-fA-F]{40}", ref) else None


def _read_raw_github(location):
    with urlopen(str(location), timeout=30) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise CatalogError("Catalog exceeds 2 MB")
    return raw


def resolve_catalog_manifest(location):
    """Return the raw GitHub catalog URL named by a stable manifest URL."""
    _raw_github_ref(location)
    manifest = yaml.safe_load(_read_raw_github(location).decode("utf-8"))
    if not isinstance(manifest, dict):
        raise CatalogError("Catalog manifest must be a mapping")
    release = manifest.get("catalog_release")
    url = manifest.get("catalog_url")
    if url is None or (isinstance(url, str) and not url.strip()):
        raise MissingCatalogError("Catalog manifest requires catalog_url")
    if not isinstance(release, str) or not release.strip():
        raise CatalogError("Catalog manifest requires catalog_release")
    if not isinstance(url, str):
        raise CatalogError("Catalog manifest requires catalog_url")
    _raw_github_ref(url)
    return url


def load_catalog(location, commit=None):
    if str(location).startswith("https://"):
        pinned = _raw_github_ref(location)
        if commit and (pinned is None or commit.lower() != pinned):
            raise CatalogError("catalog commit disagrees with URL")
        raw = _read_raw_github(location)
        commit = pinned
    else:
        raw = Path(location).read_bytes()
    if commit and not re.fullmatch(r"[0-9a-fA-F]{40}", commit):
        raise CatalogError("Commit must be a full 40-character SHA")
    return Catalog(
        yaml.safe_load(raw.decode("utf-8")), commit=commit, digest=hashlib.sha256(raw).hexdigest()
    )


