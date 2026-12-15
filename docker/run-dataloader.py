"""Adapt Docker environment variables to the upstream ES loader's YAML CLI."""

import logging
import os
import sys
import tempfile
from pathlib import Path

import yaml
from icdc_jbrowse_reference.canonical_reference import MissingCatalogError
from icdc_jbrowse_reference.reference_loader import reference_catalog_from_definition


def build_config(environment):
    return {
        "Config": {
            "neo4j_uri": environment["NEO4J_URI"],
            "neo4j_user": environment["NEO4J_USER"],
            "neo4j_password": environment["NEO4J_PASSWORD"],
            "es_host": environment["ES_HOST"],
            "jbrowse": {
                "file_service_api": environment["FILE_SERVICE_API"],
                "reference_catalog_manifest_url": environment.get("REFERENCE_CATALOG_MANIFEST_URL"),
            },
            "model_files": ["/app/model/icdc-model.yml", "/app/model/icdc-model-props.yml"],
            "prop_file": "/app/config/props-icdc.yml",
        }
    }


class LoaderErrors(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.failed = False

    def emit(self, record):
        self.failed = True


def run_loader(loader, config, indices, directory, resolve_catalog):
    logger = loader.logger
    definitions = []
    for definition in indices["Indices"]:
        if definition.get("type") == "about_file":
            logger.warning("Skipping %s: no about-page YAML configured", definition["index_name"])
        else:
            definitions.append(definition)
    if any(definition.get("type") == "reference" for definition in definitions):
        catalog_error = None
        try:
            catalog_url = resolve_catalog(config["Config"])
        except MissingCatalogError as error:
            catalog_error = str(error)
            catalog_url = None
        if catalog_url:
            # The upstream CLI expects the resolved catalog URL, not the manifest.
            config["Config"]["jbrowse"]["reference_catalog_url"] = catalog_url
        else:
            loadable = []
            for definition in definitions:
                if definition.get("type") == "reference" and (
                    catalog_error or not reference_catalog_from_definition(definition)
                ):
                    logger.warning(
                        "Skipping %s: %s", definition["index_name"],
                        catalog_error or "Set REFERENCE_CATALOG_MANIFEST_URL",
                    )
                else:
                    loadable.append(definition)
            definitions = loadable
    if not definitions:
        raise ValueError("No index definitions to load")

    config_path = Path(directory) / "config.yml"
    indices_path = Path(directory) / "indices.yml"
    config_path.write_text(yaml.safe_dump(config))
    indices_path.write_text(yaml.safe_dump({"Indices": definitions}, sort_keys=False))
    errors = LoaderErrors()
    logger.addHandler(errors)
    previous_args = sys.argv
    try:
        sys.argv = ["es_loader.py", str(indices_path), str(config_path)]
        loader.main()
    finally:
        sys.argv = previous_args
        logger.removeHandler(errors)
    if errors.failed:
        raise RuntimeError("Index loading failed; see ESLoader errors above")


def main():
    import es_loader
    from icdc_jbrowse_reference.reference_loader import resolve_reference_catalog

    config = build_config(os.environ)
    with Path("/app/config/indices.yml").open() as source:
        indices = yaml.safe_load(source)
    with tempfile.TemporaryDirectory(prefix="icdc-dataloader-") as directory:
        run_loader(es_loader, config, indices, directory, resolve_reference_catalog)


if __name__ == "__main__":
    main()
