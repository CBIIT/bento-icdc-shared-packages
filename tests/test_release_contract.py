"""Guard against missing packages and release/tag version drift."""

import importlib.util
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("icdc_project", ROOT / "scripts/project.py")
project = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = project
spec.loader.exec_module(project)


class ReleaseContractTests(unittest.TestCase):
    def test_every_package_is_included_in_repository_commands(self):
        actual = {p.parent.name for p in (ROOT / "packages").glob("*/pyproject.toml")}
        self.assertEqual(actual, set(project.PACKAGES))

    def test_new_manifest_is_discovered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "packages/icdc-extra").mkdir(parents=True)
            (root / "packages/icdc-extra/pyproject.toml").touch()
            original_root = project.ROOT
            try:
                project.ROOT = root
                self.assertEqual(project.discover_packages(), ("icdc-extra",))
            finally:
                project.ROOT = original_root

    def test_tag_must_match_source_versions(self):
        version = project.check_versions()
        self.assertEqual(project.check_versions(f"v{version}"), version)
        with self.assertRaisesRegex(ValueError, "does not match"):
            project.check_versions("v999.0.0")

    def test_build_reads_the_imported_package_version(self):
        for package in project.PACKAGES:
            with self.subTest(package=package):
                base = ROOT / "packages" / package
                metadata = tomllib.loads((base / "pyproject.toml").read_text())
                self.assertEqual(metadata["project"]["name"], package)
                self.assertEqual(metadata["project"]["dynamic"], ["version"])
                source = base / metadata["tool"]["hatch"]["version"]["path"]
                self.assertEqual(source, project.version_file(package))
                self.assertTrue(source.is_file())

    def test_set_version_updates_all_packages_and_rejects_stale_tag(self):
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory) / "checkout"
            shutil.copytree(ROOT, checkout, ignore=shutil.ignore_patterns(
                ".git", "__pycache__", ".pytest_cache", "dist", "build"
            ))
            script = checkout / "scripts/project.py"
            result = subprocess.run(
                [sys.executable, str(script), "set-version", "--version", "0.2.0rc1"],
                check=True, capture_output=True, text=True,
            )
            self.assertIn("0.2.0rc1", result.stdout)
            for package in project.PACKAGES:
                relative = project.version_file(package).relative_to(ROOT)
                self.assertIn('"0.2.0rc1"', (checkout / relative).read_text())
            subprocess.run(
                [sys.executable, str(script), "check", "--tag", "v0.2.0rc1"],
                check=True, capture_output=True, text=True,
            )
            result = subprocess.run(
                [sys.executable, str(script), "check", "--tag", "v0.1.0"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("does not match", result.stderr)


if __name__ == "__main__":
    unittest.main()
