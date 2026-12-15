"""Check Docker configuration and failure handling around the upstream loader."""

import importlib.util
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import yaml
from icdc_jbrowse_reference.canonical_reference import MissingCatalogError

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "docker_dataloader", ROOT / "docker/run-dataloader.py"
)
dataloader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dataloader)


class DockerDataloaderTests(unittest.TestCase):
    def setUp(self):
        self.environment = {
            "NEO4J_URI": "neo4j://neo4j:7687",
            "NEO4J_USER": "neo4j",
            "NEO4J_PASSWORD": "password: # ' \"",
            "ES_HOST": "http://opensearch:9200",
            "FILE_SERVICE_API": "https://example.org/files/",
            "REFERENCE_CATALOG_MANIFEST_URL": "https://example.org/current.yml",
        }
        self.config = dataloader.build_config(self.environment)
        self.logger = logging.getLogger(self.id())
        self.logger.setLevel(logging.INFO)
        self.resolver = Mock(return_value="https://example.org/pinned/references.yml")

    def test_environment_is_written_as_yaml_and_about_page_is_explicitly_skipped(self):
        definitions = [
            {"index_name": "files", "type": "neo4j"},
            {"index_name": "about_page", "type": "about_file"},
            {"index_name": "model_nodes", "type": "model", "subtype": "node"},
        ]
        received = {}

        def main():
            received["indices"] = yaml.safe_load(Path(sys.argv[1]).read_text())
            received["config"] = yaml.safe_load(Path(sys.argv[2]).read_text())["Config"]

        previous_args = sys.argv
        with tempfile.TemporaryDirectory() as directory, self.assertLogs(
            self.logger, level="WARNING"
        ) as logs:
            dataloader.run_loader(
                SimpleNamespace(logger=self.logger, main=main),
                self.config, {"Indices": definitions}, directory, self.resolver,
            )
        self.assertIn("Skipping about_page", logs.output[0])
        self.assertEqual(received["indices"]["Indices"], [definitions[0], definitions[2]])
        for key in ("neo4j_uri", "neo4j_user", "neo4j_password", "es_host"):
            self.assertEqual(received["config"][key], self.environment[key.upper()])
        self.assertEqual(received["config"]["jbrowse"], {
            "file_service_api": self.environment["FILE_SERVICE_API"],
            "reference_catalog_manifest_url": self.environment["REFERENCE_CATALOG_MANIFEST_URL"],
        })
        self.assertEqual(
            received["config"]["model_files"],
            ["/app/model/icdc-model.yml", "/app/model/icdc-model-props.yml"],
        )
        self.assertEqual(received["config"]["prop_file"], "/app/config/props-icdc.yml")
        self.resolver.assert_not_called()
        self.assertIs(sys.argv, previous_args)

    def test_manifest_is_resolved_for_upstream_reference_index(self):
        def main():
            config = yaml.safe_load(Path(sys.argv[2]).read_text())["Config"]
            self.assertEqual(
                config["jbrowse"]["reference_catalog_url"],
                self.resolver.return_value,
            )
            self.assertEqual(
                config["jbrowse"]["reference_catalog_manifest_url"],
                self.environment["REFERENCE_CATALOG_MANIFEST_URL"],
            )

        with tempfile.TemporaryDirectory() as directory:
            dataloader.run_loader(
                SimpleNamespace(logger=self.logger, main=main), self.config,
                {"Indices": [{"index_name": "reference", "type": "reference"}]},
                directory, self.resolver,
            )
        self.resolver.assert_called_once()
        self.assertEqual(
            self.resolver.call_args.args[0]["jbrowse"]["reference_catalog_manifest_url"],
            self.environment["REFERENCE_CATALOG_MANIFEST_URL"],
        )

    def test_missing_catalog_skips_reference_but_loads_files(self):
        files = {"index_name": "files", "type": "neo4j"}
        references = {"index_name": "reference", "type": "reference"}

        def main():
            definitions = yaml.safe_load(Path(sys.argv[1]).read_text())["Indices"]
            self.assertEqual(definitions, [files])

        for resolver, reason in (
            (Mock(return_value=None), "Set REFERENCE_CATALOG_MANIFEST_URL"),
            (Mock(side_effect=MissingCatalogError("Catalog manifest requires catalog_url")),
             "Catalog manifest requires catalog_url"),
        ):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as directory:
                loader = SimpleNamespace(logger=self.logger, main=Mock(side_effect=main))
                with self.assertLogs(self.logger, level="WARNING") as logs:
                    dataloader.run_loader(
                        loader, self.config, {"Indices": [files, references]}, directory, resolver,
                    )
                loader.main.assert_called_once_with()
                self.assertIn(f"Skipping reference: {reason}", logs.output[0])

    def test_logged_index_failure_causes_nonzero_exit_instead_of_success(self):
        def main():
            self.logger.error('There is an error in the "files" index definition')

        previous_args = sys.argv
        with tempfile.TemporaryDirectory() as directory, self.assertLogs(
            self.logger, level="ERROR"
        ), self.assertRaisesRegex(RuntimeError, "Index loading failed"):
            dataloader.run_loader(
                SimpleNamespace(logger=self.logger, main=main), self.config,
                {"Indices": [{"index_name": "files", "type": "neo4j"}]},
                directory, self.resolver,
            )
        self.assertIs(sys.argv, previous_args)
        self.assertFalse(any(isinstance(h, dataloader.LoaderErrors) for h in self.logger.handlers))

    def test_loader_exception_is_propagated_and_process_arguments_are_restored(self):
        previous_args = sys.argv
        with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(
            ConnectionError, "unavailable"
        ):
            dataloader.run_loader(
                SimpleNamespace(logger=self.logger, main=Mock(side_effect=ConnectionError(
                    "unavailable"
                ))), self.config, {"Indices": [{"index_name": "files"}]},
                directory, self.resolver,
            )
        self.assertIs(sys.argv, previous_args)
        self.assertFalse(any(isinstance(h, dataloader.LoaderErrors) for h in self.logger.handlers))


if __name__ == "__main__":
    unittest.main()
