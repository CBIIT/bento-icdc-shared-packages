"""Reference summary publication and Bento compatibility tests."""

import gzip
import importlib.util
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import yaml
from icdc_jbrowse_reference import cli, index_references, remote_headers
from icdc_jbrowse_reference import reference_loader as loader
from icdc_jbrowse_reference.canonical_reference import Catalog, CatalogError

CATALOG = """\
catalog_version: 1
default_reference: demo
references:
  - id: demo
    aliases: [DemoRef1]
    assembly:
      name: DemoAssembly
    distribution:
      id: demo-distribution
    browser_support_status: supported
    initial_region: chrDemo:1..20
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

    def get_mapping(self, *, index):
        return {index: {"mappings": self.mappings[index]}}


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

    def test_summary_publication_and_repeat_load_with_legacy_adapter(self):
        client = SearchClient()
        client.indices.docs["files"] = {
            uuid: {"study_code": ["Study / A"], "uuid": uuid,
                   "file_name": file, "file_format": "BAM", "type": "file"}
            for uuid, file in [("02", "b.bam"), ("01", "a.bam"), ("00", "a.bam.bai")]
        }
        config = {"index_name": "reference", "source_index": "files", "reference_overrides": []}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.yml"
            path.write_text(CATALOG, encoding="utf-8")
            with (
                patch.object(loader, "get_file_download_url", return_value="fixture.bam"),
                patch.object(loader, "read_reference_metadata", side_effect=lambda _, fmt, uuid:
                             (loader.bam_evidence({"SQ": [{"AS": "DemoRef1"}]}, uuid),
                              None)) as read,
            ):
                result = loader.load_reference_index(
                    SimpleNamespace(es_client=client), config, "https://example.invalid/", path
                )
                self.assertEqual(result, {"collected": 1, "missing": 0, "error": 0})
                self.assertEqual(
                    [call.args for call in read.call_args_list],
                    [("fixture.bam", "BAM", "01"), ("fixture.bam", "BAM", "02")],
                )
            doc = client.indices.docs["reference"]["Study%20%2F%20A:BAM"]
            self.assertEqual(doc, {
                "study_code": "Study / A", "file_format": "BAM", "status": "collected",
                "inspected_file_uuid": ["01", "02"], "reference_id": "demo",
                "reference_assembly": "DemoAssembly",
                "reference_distribution": "demo-distribution", "mapping_status": "matched",
                "browser_support_status": "supported", "initial_region": "chrDemo:1..20",
            })
            self.assertEqual(client.indices.mappings["reference"]["dynamic"], "strict")

            path.write_text(CATALOG + """\
unresolved_references:
  - id: pending
    base_reference: demo
    status: pending_verification
    affected_studies: ["Study / A"]
""", encoding="utf-8")
            with patch.object(loader, "read_reference_metadata", return_value=([], None)):
                result = loader.index_references(
                    client, config, catalog_location=path, resolve_file=lambda _: "fixture.bam",
                )
            self.assertEqual(result["missing"], 1)
            self.assertEqual(client.cleared, 2)
            doc = client.indices.docs["reference"]["Study%20%2F%20A:BAM"]
            self.assertEqual(doc, {
                "study_code": "Study / A", "file_format": "BAM", "status": "missing",
                "inspected_file_uuid": [], "reference_id": None,
                "reference_assembly": None, "reference_distribution": None,
                "mapping_status": "unmatched", "browser_support_status": "unknown",
                "initial_region": None,
            })

    def test_catalog_unknown_conflict_and_invalid_summary_values(self):
        data = yaml.safe_load(CATALOG)
        other = Catalog(data).map_evidence([{"key": "AS", "value": "OtherRef2"}])
        self.assertEqual(other, {
            "reference_id": "other", "mapping_status": "matched",
            "reference_assembly": None, "reference_distribution": None,
            "browser_support_status": "unknown", "initial_region": None,
        })
        conflict = Catalog(data).map_evidence([
            {"key": "AS", "value": "DemoRef1"}, {"key": "AS", "value": "OtherRef2"},
        ])
        self.assertEqual(conflict, {**other, "reference_id": None, "mapping_status": "conflict"})
        for field in ("browser_support_status", "initial_region", "assembly", "distribution"):
            with self.subTest(field=field):
                invalid = yaml.safe_load(CATALOG)
                invalid["references"][0][field] = ["not a valid value"]
                with self.assertRaises(CatalogError):
                    Catalog(invalid)

    def test_initial_region_precedence(self):
        catalog = Catalog(yaml.safe_load(CATALOG))
        file_region = "chrFile:101..110"
        matched = {"reference_seq_evidence": [{"key": "AS", "value": "DemoRef1"}]}
        for doc, status, reference, region in (
            ({**matched, "initial_region": file_region}, "matched", "demo", file_region),
            (matched, "matched", "demo", "chrDemo:1..20"),
            ({"initial_region": file_region}, "unmatched", None, file_region),
            ({}, "unmatched", None, None),
        ):
            with self.subTest(doc=doc):
                fields = loader.canonical_fields(doc, catalog)
                self.assertEqual(fields["mapping_status"], status)
                self.assertEqual(fields["reference_id"], reference)
                self.assertEqual(fields["initial_region"], region)

    def test_rejects_retired_reference_overrides(self):
        entry = {"study_code": "DEMO", "file_format": "BAM", "reference_id": "demo"}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.yml"
            path.write_text(CATALOG, encoding="utf-8")
            definition = {"index_name": "reference", "reference_overrides": [entry]}
            with (
                patch.object(loader, "read_reference_metadata", return_value=([], None)),
                self.assertRaisesRegex(ValueError, "reference_overrides is retired"),
            ):
                index_references(
                    SearchClient(), definition, catalog_location=path,
                    documents=[{"uuid": "01", "study_code": "DEMO", "file_format": "BAM"}],
                    resolve_file=lambda _: "fixture.bam",
                )

    def test_rejects_legacy_mapping_and_existing_evidence_index(self):
        client = SearchClient()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.yml"
            path.write_text(CATALOG, encoding="utf-8")
            arguments = {
                "catalog_location": path, "resolve_file": lambda _: "fixture.bam",
                "documents": [{"uuid": "01", "study_code": "DEMO", "file_format": "BAM"}],
            }
            with self.assertRaisesRegex(ValueError, "Unsupported reference summary mapping"):
                index_references(client, {
                    "index_name": "reference",
                    "mapping": {"reference_seq_evidence": {"type": "object"}},
                }, **arguments)
            client.indices.docs["reference"] = {}
            client.indices.mappings["reference"] = {
                "properties": {"reference_seq_evidence": {"type": "object"}},
            }
            with self.assertRaisesRegex(ValueError, "new empty index"):
                index_references(client, {"index_name": "reference"}, **arguments)

    def test_example_mappings_publish_only_summary_fields(self):
        root = Path(__file__).resolve().parents[3] / "examples" / "jbrowse-reference"
        for name in ("reference_index.yml", "reference_index.icdc.yml"):
            with self.subTest(name=name), TemporaryDirectory() as directory:
                definition, = yaml.safe_load((root / name).read_text())["Indices"]
                path = Path(directory) / "catalog.yml"
                path.write_text(CATALOG, encoding="utf-8")
                client = SearchClient()
                with patch.object(loader, "read_reference_metadata", return_value=([
                    {"key": "AS", "value": "DemoRef1"},
                    {"key": "header_line", "value": "@PG\tCL:tool /private/path"},
                ], None)):
                    index_references(
                        client, definition, catalog_location=path,
                        documents=[{"uuid": "01", "study_code": "DEMO", "file_format": "BAM"}],
                        resolve_file=lambda _: "fixture.bam",
                    )
                doc = client.indices.docs["reference"]["DEMO:BAM"]
                self.assertEqual(
                    set(doc), set(definition["mapping"]) - {"error_type"},
                )
                self.assertNotIn("/private/path", str(doc))

    def test_catalog_manifest_resolves_branch_and_pinned_catalog_urls(self):
        from icdc_jbrowse_reference import canonical_reference

        branch = "https://raw.githubusercontent.com/CBIIT/repo/refs/heads/ICDC-4322"
        manifest = f"{branch}/catalog/current.yml"
        unpinned = f"{branch}/catalog/references-v1.0.0.yml"
        pinned = (
            "https://raw.githubusercontent.com/CBIIT/repo/" + "a" * 40
            + "/catalog/references-v1.0.0.yml"
        )
        config = {"jbrowse": {
            "reference_catalog_manifest_url": manifest,
            "reference_catalog_url": "https://raw.githubusercontent.com/CBIIT/repo/main/old.yml",
        }}
        for catalog_url in (unpinned, pinned):
            with self.subTest(catalog_url=catalog_url), patch.object(
                canonical_reference, "urlopen", return_value=BytesIO(
                    f"catalog_release: v1.0.0\ncatalog_url: {catalog_url}\n".encode()
                ),
            ) as request:
                self.assertEqual(loader.resolve_reference_catalog(config), catalog_url)
            request.assert_called_once_with(manifest, timeout=30)
        for body in (
            f"catalog_url: {pinned}\n",
            "catalog_release: v1.0.0\ncatalog_url: https://example.org/references.yml\n",
        ):
            with self.subTest(body=body), patch.object(
                canonical_reference, "urlopen", return_value=BytesIO(body.encode()),
            ), self.assertRaises(CatalogError):
                loader.resolve_reference_catalog(config)

        for field in ("", "catalog_url: '  '\n"):
            with self.subTest(field=field), patch.object(
                canonical_reference, "urlopen", return_value=BytesIO(
                    f"catalog_release: v1.0.0\n{field}".encode()
                ),
            ), self.assertRaisesRegex(
                canonical_reference.MissingCatalogError, "requires catalog_url"
            ):
                loader.resolve_reference_catalog(config)

    def test_blank_manifest_allows_a_direct_catalog_url(self):
        url = "https://raw.githubusercontent.com/CBIIT/repo/main/catalog.yml"
        config = {"jbrowse": {"reference_catalog_manifest_url": "  "}}
        self.assertIsNone(loader.resolve_reference_catalog(config))
        config["jbrowse"]["reference_catalog_url"] = url
        self.assertEqual(loader.resolve_reference_catalog(config), url)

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
                patch.object(loader, "read_reference_metadata", return_value=([], None)),
            ):
                result = cli.run(config, definitions, resolve_file=lambda _: "example.bam")
            self.assertEqual(result["reference"]["missing"], 1)
            self.assertEqual(client.cleared, 1)
            config.write_text(
                "Config:\n  reference_remap_only: true\n", encoding="utf-8",
            )
            with patch.object(cli, "open_search") as open_search:
                with self.assertRaisesRegex(ValueError, "retired"):
                    cli.run(config, definitions)
                open_search.assert_not_called()

    def test_write_failure_is_not_reported_as_success(self):
        client = SearchClient()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.yml"
            path.write_text(CATALOG, encoding="utf-8")
            with (
                patch.object(loader, "read_reference_metadata", return_value=([], None)),
                patch.object(client, "index", side_effect=RuntimeError("write rejected")),
                self.assertRaisesRegex(RuntimeError, "write rejected"),
            ):
                index_references(
                    client, {"index_name": "reference"}, catalog_location=path,
                    documents=[{"uuid": "01", "study_code": "DEMO", "file_format": "BAM"}],
                    resolve_file=lambda _: "fixture.bam",
                )

    def test_parent_supplies_file_rows_and_endpoint(self):
        client = SearchClient()
        del client.indices.docs["files"]
        with TemporaryDirectory() as directory:
            catalog = Path(directory) / "parent-catalog.yml"
            catalog.write_text(CATALOG, encoding="utf-8")
            with (
                patch.object(loader, "get_file_download_url", return_value="example.bam") as url,
                patch.object(loader, "read_reference_metadata") as read,
            ):
                read.return_value = (
                    loader.bam_evidence({"SQ": [{"AS": "DemoRef1"}]}, "01"), None,
                )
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
            self.assertIsNone(doc["reference_assembly"])
            self.assertIsNone(doc["reference_distribution"])
            self.assertIsNone(doc["initial_region"])
            self.assertEqual(doc["browser_support_status"], "unknown")
            self.assertNotIn("reference_seq_evidence", doc)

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
                    evidence, region = loader.read_reference_metadata(str(path), fmt, "fixture")
                    self.assertIn("DemoRef1", {line["value"] for line in evidence})
                    self.assertIsNone(region)

    @unittest.skipUnless(importlib.util.find_spec("pysam"), "pysam is required for binary fixtures")
    def test_initial_region_from_local_and_remote_records(self):
        import pysam

        with TemporaryDirectory() as directory:
            root = Path(directory)
            bam = root / "demo.bam"
            with pysam.AlignmentFile(str(bam), "wb", header={
                "SQ": [{"SN": "chrDemo", "LN": 1000, "AS": "DemoRef1"}],
            }) as stream:
                unmapped = pysam.AlignedSegment()
                unmapped.query_name = "unmapped"
                unmapped.flag = 4
                unmapped.query_sequence = "AAAA"
                stream.write(unmapped)
                mapped = pysam.AlignedSegment()
                mapped.query_name = "mapped"
                mapped.reference_id = 0
                mapped.reference_start = 100
                mapped.query_sequence = "A" * 17
                # Soft clips and insertions do not consume reference bases; D/N do.
                mapped.cigarstring = "2S5M3I2D4N7M"
                stream.write(mapped)
            vcf = root / "demo.vcf"
            vcf.write_text(
                "##fileformat=VCFv4.2\n##reference=DemoRef1\n"
                "##contig=<ID=chrDemo,length=1000>\n"
                "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
                "chrDemo\t201\t.\tATG\tA\t.\tPASS\t.\n"
                "chrDemo\t501\t.\tA\tG\t.\tPASS\t.\n", encoding="utf-8",
            )
            compressed = root / "demo.vcf.gz"
            compressed.write_bytes(gzip.compress(vcf.read_bytes()))
            for path, fmt, expected in (
                (bam, "BAM", "chrDemo:101..118"),
                (vcf, "VCF", "chrDemo:201..203"),
                (compressed, "VCF", "chrDemo:201..203"),
            ):
                with self.subTest(file=path.name):
                    evidence, region = loader.read_reference_metadata(str(path), fmt, "fixture")
                    self.assertEqual(region, expected)
                    with patch.object(remote_headers, "urlopen",
                                      return_value=BytesIO(path.read_bytes())) as request:
                        remote = loader.read_reference_metadata(
                            "https://files.example.invalid/fixture", fmt, "fixture",
                        )
                    self.assertEqual(remote, (evidence, region))
                    request.assert_called_once()
            raw_bam = gzip.decompress(bam.read_bytes())
            with patch.object(remote_headers, "MAX_RECORD_BYTES", 32):
                with self.assertRaisesRegex(ValueError, "scan exceeds"):
                    remote_headers.read_bam_metadata(BytesIO(raw_bam))
            with self.assertRaisesRegex(ValueError, "Truncated BAM"):
                remote_headers.read_bam_metadata(BytesIO(raw_bam[:-2]))
            with patch.object(remote_headers, "MAX_RECORD_BYTES", 10):
                with self.assertRaisesRegex(ValueError, "VCF record exceeds"):
                    remote_headers.read_vcf_metadata(BytesIO(vcf.read_bytes()))

    def test_malformed_vcf_record_is_an_explicit_collection_error(self):
        catalog = Catalog(yaml.safe_load(CATALOG))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bad.vcf"
            path.write_text(
                "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
                "chr1\t0\t.\tA\tG\t.\tPASS\t.\n", encoding="utf-8",
            )
            with self.assertLogs(loader.logger, level="WARNING") as logs:
                _, doc = next(loader.build_reference_documents(
                    {("DEMO", "VCF"): ["01"]}, lambda _: str(path), catalog,
                ))
            self.assertEqual(doc["status"], "error")
            self.assertEqual(doc["inspected_file_uuid"], [])
            self.assertEqual(doc["error_type"], "ValueError")
            self.assertIn("stage=header_read", str(logs.output))

    def test_samples_configured_files_per_study_and_format(self):
        documents = [
            {"uuid": f"{index:02}", "study_code": ["A", "B"], "file_format": "BAM"}
            for index in range(7)
        ] + [
            {"uuid": "00", "study_code": "A", "file_format": "BAM"},
            {"uuid": "v1", "study_code": "A", "file_name": "x.vcf.gz"},
        ]
        selected = loader.select_representatives(documents)
        self.assertEqual(selected[("A", "BAM")], ["00", "01", "02", "03", "04", "05", "06"])
        self.assertEqual(selected[("B", "BAM")], selected[("A", "BAM")])
        self.assertEqual(selected[("A", "VCF")], ["v1"])
        data = yaml.safe_load(CATALOG)
        self.assertEqual(Catalog(data).files_per_study_format, 5)
        self.assertEqual(Catalog({**data, "files_per_study_format": 2}).files_per_study_format, 2)
        for invalid in (0, -1, True, "5", 1.5):
            with self.subTest(invalid=invalid), self.assertRaises(CatalogError):
                Catalog({**data, "files_per_study_format": invalid})

    def test_combines_sampled_files_into_one_summary(self):
        catalog = Catalog({**yaml.safe_load(CATALOG), "files_per_study_format": 2})
        results = {
            "01": RuntimeError("unreachable"),
            "02": ([], "chrDemo:5..9"),
            "03": ([{"key": "AS", "value": "DemoRef1"}], "chrDemo:50..60"),
            "04": ([{"key": "AS", "value": "OtherRef2"}], None),
            "05": ([{"key": "AS", "value": "UnknownRef"}], "chrOther:10..20"),
            "06": ([
                {"key": "AS", "value": "DemoRef1"}, {"key": "AS", "value": "OtherRef2"},
            ], "chrOther:20..30"),
        }

        def read(_, fmt, uuid):
            if isinstance(results[uuid], Exception):
                raise results[uuid]
            return results[uuid]

        def summarize(uuids):
            with patch.object(loader, "read_reference_metadata", side_effect=read) as inspect:
                _, doc = next(loader.build_reference_documents(
                    {("DEMO", "BAM"): uuids}, lambda uuid: uuid, catalog,
                ))
            return {**doc, **loader.canonical_fields(doc, catalog)}, inspect.call_count

        with self.assertLogs(loader.logger, level="WARNING"):
            partial, _ = summarize(["01", "02", "05", "06", "03"])
        self.assertEqual(partial["status"], "collected")
        self.assertEqual(partial["error_type"], "RuntimeError")
        self.assertEqual(partial["inspected_file_uuid"], ["03"])
        self.assertEqual(partial["mapping_status"], "matched")
        self.assertEqual(partial["reference_id"], "demo")
        self.assertEqual(partial["initial_region"], "chrDemo:50..60")

        conflict, attempts = summarize(["02", "05", "06", "03", "04", "07"])
        self.assertEqual(attempts, 5)
        self.assertEqual(conflict["inspected_file_uuid"], ["03", "04"])
        self.assertEqual(conflict["mapping_status"], "conflict")
        self.assertIsNone(conflict["reference_id"])
        self.assertNotIn("error_type", conflict)

        with self.assertLogs(loader.logger, level="WARNING"):
            failed, _ = summarize(["01"])
        self.assertEqual(failed["status"], "error")
        self.assertEqual(failed["mapping_status"], "error")

    def test_file_service_timeout_skips_to_next_study_format(self):
        catalog = Catalog(yaml.safe_load(CATALOG))

        class ReadTimeout(Exception):
            pass

        resolved = []

        def resolve(uuid):
            resolved.append(uuid)
            if uuid == "slow-1":
                raise ReadTimeout()
            return uuid

        def read(_, fmt, uuid):
            return ([{"key": "AS", "value": "DemoRef1"}], None)
        with patch.object(loader, "read_reference_metadata", side_effect=read):
            with self.assertLogs(loader.logger, level="WARNING") as logs:
                docs = dict(loader.build_reference_documents(
                    {("SLOW", "BAM"): ["slow-1", "slow-2"], ("ZOK", "BAM"): ["ok-1"]},
                    resolve, catalog,
                ))
        self.assertEqual(resolved, ["slow-1", "ok-1"])
        self.assertEqual(docs["SLOW:BAM"]["status"], "error")
        self.assertEqual(docs["SLOW:BAM"]["error_type"], "ReadTimeout")
        self.assertEqual(docs["ZOK:BAM"]["inspected_file_uuid"], ["ok-1"])
        self.assertTrue(any("skipping remaining files" in line for line in logs.output))

    def test_stops_after_30_attempts_even_without_reaching_the_target(self):
        client = SearchClient()
        documents = [
            {"uuid": f"{number:03}", "study_code": "DEMO", "file_format": "VCF"}
            for number in range(31, 0, -1)
        ]

        def read(_, fmt, uuid):
            reference = "DemoRef1" if uuid in {"030", "031"} else "UnknownRef"
            return loader.vcf_evidence(f"##reference={reference}", uuid), None

        with TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.yml"
            path.write_text(CATALOG, encoding="utf-8")
            with patch.object(loader, "read_reference_metadata", side_effect=read) as inspect:
                counts = index_references(
                    client, {"index_name": "reference"}, catalog_location=path,
                    documents=documents, resolve_file=lambda uuid: uuid,
                )
        self.assertEqual(
            [call.args[2] for call in inspect.call_args_list],
            [f"{number:03}" for number in range(1, 31)],
        )
        self.assertEqual(counts, {"collected": 1, "missing": 0, "error": 0})
        doc = client.indices.docs["reference"]["DEMO:VCF"]
        self.assertEqual(doc["inspected_file_uuid"], ["030"])
        self.assertEqual(doc["reference_id"], "demo")
