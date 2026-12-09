"""Run the JBrowse reference indexer without the Bento loader."""

import argparse
import json
import logging
import os
from contextlib import closing
from pathlib import Path

import yaml

from .reference_loader import (
    index_references,
    resolve_file_service_api,
    resolve_reference_catalog,
)


def read_yaml(path, key, expected_type):
    values = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(values, dict) or not isinstance(values.get(key), expected_type):
        raise ValueError(f"{path.name} requires a {key} of type {expected_type.__name__}")
    return values[key]


def open_search(config):
    from opensearchpy import OpenSearch

    url = os.environ.get("OPENSEARCH_URL") or config.get("es_host")
    if not url or not url.startswith(("https://", "http://")):
        raise ValueError("Set Config.es_host or OPENSEARCH_URL to an HTTP(S) URL")
    user = os.environ.get("OPENSEARCH_USER")
    password = os.environ.get("OPENSEARCH_PASSWORD")
    if bool(user) != bool(password):
        raise ValueError("Set both OPENSEARCH_USER and OPENSEARCH_PASSWORD")
    options = {"http_auth": (user, password)} if user else {}
    return OpenSearch(hosts=[url], timeout=60, **options)


def catalog_path(location, directory):
    if location and not str(location).startswith("https://"):
        return directory / location
    return location


def run(config_path, definitions_path, *, catalog=None, remap_only=False, resolve_file=None):
    """Read reference candidates from the files index or remap stored evidence."""
    config = read_yaml(config_path, "Config", dict)
    entries = read_yaml(definitions_path, "Indices", list)
    if any(not isinstance(entry, dict) for entry in entries):
        raise ValueError("Each entry under Indices must be a mapping")
    definitions = [entry for entry in entries if entry.get("type") == "reference"]
    if not definitions:
        raise ValueError("No type: reference index definitions found")

    remap_only = remap_only or config.get("reference_remap_only", False)
    file_service_api = None
    if not remap_only and resolve_file is None:
        file_service_api = resolve_file_service_api(config)
    configured_catalog = (
        catalog_path(catalog, Path.cwd()) if catalog else
        catalog_path(resolve_reference_catalog(config), config_path.parent)
    )

    summaries = {}
    with closing(open_search(config)) as client:
        for definition in definitions:
            location = configured_catalog or catalog_path(
                definition.get("reference_catalog_url")
                or definition.get("catalog_file")
                or definition.get("catalog_url"),
                definitions_path.parent,
            )
            counts = index_references(
                client, definition, catalog_location=location, file_service_api=file_service_api,
                resolve_file=resolve_file, remap_only=remap_only,
            )
            summaries[definition["index_name"]] = counts
    return summaries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config_file", type=Path)
    parser.add_argument("--definitions", type=Path, default=Path("reference_index.yml"))
    parser.add_argument("--catalog", help="Override the reference catalog path or raw GitHub URL")
    parser.add_argument("--remap-only", action="store_true", help="Remap stored header evidence")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("opensearch").setLevel(logging.WARNING)
    try:
        summary = run(
            args.config_file, args.definitions, catalog=args.catalog,
            remap_only=args.remap_only,
        )
    except (KeyError, OSError, ValueError, yaml.YAMLError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(summary, sort_keys=True))
    return int(any(counts["error"] for counts in summary.values()))


if __name__ == "__main__":
    raise SystemExit(main())
