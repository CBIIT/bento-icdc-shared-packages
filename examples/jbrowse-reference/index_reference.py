"""Load this example app's settings and call the shared reference indexer."""

import json
import logging
import os
from contextlib import closing
from pathlib import Path

import yaml
from icdc_jbrowse_reference import index_references
from icdc_jbrowse_reference.reference_loader import resolve_reference_catalog
from neo4j import READ_ACCESS, GraphDatabase
from neo4j.exceptions import AuthError
from opensearchpy import OpenSearch

ROOT = Path(__file__).resolve().parent


def main():
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("opensearch").setLevel(logging.WARNING)

    config = yaml.safe_load((ROOT / "es_config.icdc.yml").read_text(encoding="utf-8"))["Config"]
    definition, = yaml.safe_load(
        (ROOT / "reference_index.icdc.yml").read_text(encoding="utf-8")
    )["Indices"]
    jbrowse = config["jbrowse"]

    neo4j_uri = os.getenv("NEO4J_URI") or config["neo4j_uri"]
    neo4j_user = os.getenv("NEO4J_USER") or config["neo4j_user"]
    neo4j_password = os.getenv("NEO4J_PASSWORD")
    if not neo4j_password:
        raise ValueError("Set NEO4J_PASSWORD before running the example")
    opensearch_url = os.getenv("OPENSEARCH_URL") or config["es_host"]
    opensearch_user = os.getenv("OPENSEARCH_USER")
    opensearch_password = os.getenv("OPENSEARCH_PASSWORD")
    if bool(opensearch_user) != bool(opensearch_password):
        raise ValueError("Set both OPENSEARCH_USER and OPENSEARCH_PASSWORD")
    search_options = (
        {"http_auth": (opensearch_user, opensearch_password)} if opensearch_user else {}
    )
    file_service_api = os.getenv("FILE_SERVICE_API") or jbrowse["file_service_api"]
    catalog_location = resolve_reference_catalog(config)
    if catalog_location and not str(catalog_location).startswith("https://"):
        catalog_location = ROOT / catalog_location

    with (
        GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, neo4j_password)) as driver,
        closing(OpenSearch(hosts=[opensearch_url], timeout=60, **search_options)) as search,
        driver.session(database=config.get("neo4j_database"), default_access_mode=READ_ACCESS)
        as session,
    ):
        records = session.run(jbrowse["neo4j_query"])
        documents = (record.data() for record in records)
        counts = index_references(
            search, definition, catalog_location=catalog_location,
            file_service_api=file_service_api, documents=documents,
        )
    print(json.dumps({definition["index_name"]: counts}, sort_keys=True))
    return int(counts["error"] > 0)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AuthError:
        raise SystemExit("Neo4j rejected the supplied username or password") from None
    except (KeyError, OSError, ValueError, yaml.YAMLError) as error:
        raise SystemExit(str(error)) from None
