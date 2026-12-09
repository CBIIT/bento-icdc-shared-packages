"""Reference extraction, remapping, and Bento compatibility tests."""

import importlib.util
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from icdc_jbrowse_reference import cli, index_references
from icdc_jbrowse_reference import reference_loader as loader
from icdc_jbrowse_reference.canonical_reference import Catalog

CATALOG = """\
catalog_version: 1
default_reference: demo
references:
  - id: demo
    aliases: [DemoRef1]
    assets:
      fasta_file: demo.fa
      fai_file: demo.fa.fai
  - id: other
    aliases: [OtherRef2]
"""


class Indices:
    def __init__(self):
        self.docs = {"files": {}}
        self.mappings = {}

    def exists(self, *, index):
        return index in self.docs

    def create(self, *, index, body):
        self.docs[index] = {}
        self.mappings[index] = body["mappings"]

    def refresh(self, *, index):
        assert index in self.docs

    def put_mapping(self, *, index, body):
        self.mappings[index] = body


class SearchClient:
    def __init__(self):
        self.indices = Indices()
        self.cleared = 0

    def search(self, *, index, body, scroll):
        docs = self.indices.docs[index]
        return {
            "_scroll_id": "demo-scroll",
            "hits": {"hits": [
                {"_id": key, "_source": doc, "_seq_no": 1, "_primary_term": 1}
                for key, doc in docs.items()
                if "term" not in body["query"] or doc["type"] == "file"
            ]},
        }

    def scroll(self, *, body):
        return {"_scroll_id": body["scroll_id"], "hits": {"hits": []}}

    def clear_scroll(self, *, body):
        assert body["scroll_id"] == ["demo-scroll"]
        self.cleared += 1

    def index(self, *, index, id, body, params=None):
        if params is not None:
            assert params == {"if_seq_no": 1, "if_primary_term": 1}
        self.indices.docs[index][id] = body

    def close(self):
        pass


class ReferenceTests(unittest.TestCase):
    def test_bam_and_vcf_evidence_and_catalog_conflict(self):
        bam = loader.bam_evidence({
            "SQ": [{"AS": "DemoRef1", "UR": "/refs/DemoRef1.fa"}],
            "PG": [{"ID": "STAR", "CL": 'STAR --genomeDir "/refs/DemoRef1"'}],
        }, "bam")
        vcf = loader.vcf_evidence(
            '##contig=<ID=chr1,species="Canis, lupus",assembly="OtherRef2">', "vcf"
        )
        self.assertEqual(bam[-1]["value"], "/refs/DemoRef1")
        self.assertEqual(vcf[0]["value"], "OtherRef2")
        data = {
            "catalog_version": 1,
            "default_reference": "demo",
            "references": [
                {"id": "demo", "aliases": ["DemoRef1"]},
                {"id": "other", "aliases": ["OtherRef2"]},
            ],
        }
        match = Catalog(data).map_evidence([*bam, *vcf])
        self.assertEqual(match["mapping_status"], "conflict")
        self.assertIsNone(match["reference_id"])

    def test_sources_remap_and_legacy_call(self):
        client = SearchClient()
        client.indices.docs["files"] = {
            uuid: {"study_code": ["Study / A"], "uuid": uuid,
                   "file_name": file, "file_format": "BAM", "type": "file"}
            for uuid, file in [("02", "b.bam"), ("01", "a.bam"), ("00", "a.bam.bai")]
        }
        config = {"index_name": "reference", "source_index": "files"}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.yml"
            path.write_text(CATALOG, encoding="utf-8")
            with (
                patch.object(loader, "get_file_download_url", return_value="fixture.bam"),
                patch.object(loader, "read_reference_evidence", side_effect=lambda _, fmt, uuid:
                             loader.bam_evidence({"SQ": [{"AS": "DemoRef1"}]}, uuid)) as read,
            ):
                result = loader.load_reference_index(
                    SimpleNamespace(es_client=client), config, "https://example.invalid/", path
                )
                self.assertEqual(result, {"collected": 1, "missing": 0, "error": 0})
                read.assert_called_once_with("fixture.bam", "BAM", "01")
            doc = client.indices.docs["reference"]["Study%20%2F%20A:BAM"]
            self.assertEqual(doc["reference_assets"]["fasta_file"], "demo.fa")
            self.assertFalse(doc["sequence_verified"])

            path.write_text(
                CATALOG.replace("DemoRef1", "NewRef3").replace(
                    "    assets:\n      fasta_file: demo.fa\n      fai_file: demo.fa.fai\n", ""
                ),
                encoding="utf-8",
            )
            result = loader.index_references(
                client, config, catalog_location=path, remap_only=True
            )
            self.assertEqual(result["defaulted"], 1)
            self.assertEqual(client.cleared, 2)
            doc = client.indices.docs["reference"]["Study%20%2F%20A:BAM"]
            self.assertEqual(doc["reference_seq_evidence"][0]["value"], "DemoRef1")
            self.assertEqual(doc["reference_assets"], {})

    def test_cli_reads_candidates_from_the_files_index(self):
        client = SearchClient()
        client.indices.docs["files"]["01"] = {
            "uuid": "01", "file_name": "example.bam", "study_code": "DEMO", "type": "file",
        }
        with TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "es_config.yml"
            config.write_text(
                "Config:\n  es_host: http://localhost:9200\n"
                "  jbrowse:\n    reference_catalog_file: catalog.yml\n",
                encoding="utf-8",
            )
            definitions = root / "indices.yml"
            definitions.write_text(
                "Indices:\n  - type: reference\n    index_name: reference\n",
                encoding="utf-8",
            )
            (root / "catalog.yml").write_text(CATALOG, encoding="utf-8")
            with (
                patch.object(cli, "open_search", return_value=client),
                patch.object(loader, "read_reference_evidence", return_value=[]),
            ):
                result = cli.run(config, definitions, resolve_file=lambda _: "example.bam")
            self.assertEqual(result["reference"]["missing"], 1)
            self.assertEqual(client.cleared, 1)

    def test_parent_supplies_file_rows_and_endpoint(self):
        client = SearchClient()
        del client.indices.docs["files"]
        with TemporaryDirectory() as directory:
            catalog = Path(directory) / "parent-catalog.yml"
            catalog.write_text(CATALOG, encoding="utf-8")
            with (
                patch.object(loader, "get_file_download_url", return_value="example.bam") as url,
                patch.object(loader, "read_reference_evidence") as read,
            ):
                read.return_value = loader.bam_evidence({"SQ": [{"AS": "DemoRef1"}]}, "01")
                counts = index_references(
                    client,
                    {"index_name": "reference"},
                    catalog_location=catalog,
                    file_service_api="https://files.example.invalid/api",
                    documents=iter([
                        {"uuid": "01", "file_name": "example.bam", "study_code": "DEMO"}
                    ]),
                )
            url.assert_called_once_with("01", endpoint="https://files.example.invalid/api")
            self.assertEqual(counts, {"collected": 1, "missing": 0, "error": 0})
            self.assertEqual(client.indices.docs["reference"]["DEMO:BAM"]["reference_id"], "demo")
            self.assertEqual(client.cleared, 0)

    def test_read_error_does_not_map_to_default_or_emit_exception_message(self):
        client = SearchClient()

        def missing_file(_):
            raise OSError("private signed URL")

        with TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.yml"
            path.write_text(CATALOG, encoding="utf-8")
            with self.assertLogs(loader.logger, level="WARNING") as logs:
                result = loader.index_references(
                    client, {"index_name": "reference"}, catalog_location=path,
                    documents=[{"uuid": "01", "file_name": "a.bam", "study_code": "DEMO"}],
                    resolve_file=missing_file,
                )
            self.assertEqual(result["error"], 1)
            self.assertNotIn("signed URL", str(logs.output))
            doc = client.indices.docs["reference"]["DEMO:BAM"]
            self.assertEqual(doc["error_type"], "OSError")
            self.assertIsNone(doc["reference_id"])

    @unittest.skipUnless(importlib.util.find_spec("pysam"), "pysam is required for binary fixtures")
    def test_reads_real_header_only_files(self):
        import pysam

        with TemporaryDirectory() as directory:
            root = Path(directory)
            bam = root / "demo.bam"
            with pysam.AlignmentFile(
                str(bam), "wb", header={"SQ": [{"SN": "chrDemo", "LN": 20, "AS": "DemoRef1"}]}
            ):
                pass
            vcf = root / "demo.vcf"
            vcf.write_text(
                "##fileformat=VCFv4.2\n"
                "##reference=DemoRef1\n"
                "##contig=<ID=chrDemo,length=20,assembly=DemoRef1>\n"
                "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n",
                encoding="utf-8",
            )
            for path, fmt in ((bam, "BAM"), (vcf, "VCF")):
                with self.subTest(fmt=fmt):
                    evidence = loader.read_reference_evidence(str(path), fmt, "fixture")
                    self.assertIn("DemoRef1", {line["value"] for line in evidence})
