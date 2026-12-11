"""Repository commands. Run with: python scripts/project.py --help."""

from __future__ import annotations

import argparse
import ast
import subprocess
import sys
import tomllib
from pathlib import Path

from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]


def discover_packages() -> tuple[str, ...]:
    manifests = (ROOT / "packages").glob("*/pyproject.toml")
    packages = tuple(sorted(path.parent.name for path in manifests))
    if not packages:
        raise ValueError("No package manifests found under packages/")
    return packages


PACKAGES = discover_packages()


def version_file(package: str) -> Path:
    root = ROOT / "packages" / package
    manifest = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    if manifest["project"]["name"] != package:
        raise ValueError(f"Package directory does not match its distribution name: {package}")
    return root / manifest["tool"]["hatch"]["version"]["path"]


def package_version(package: str) -> str:
    tree = ast.parse(version_file(package).read_text(encoding="utf-8"))
    versions = [
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets
        )
    ]
    if len(versions) != 1 or not isinstance(versions[0], str):
        raise ValueError(f"Expected one literal __version__ string for {package}")
    return versions[0]


def check_versions(tag: str | None = None) -> str:
    versions = {name: package_version(name) for name in PACKAGES}
    if len(set(versions.values())) != 1:
        raise ValueError(f"Package versions must match: {versions}")
    version = next(iter(versions.values()))
    if str(Version(version)) != version:
        raise ValueError(f"Version must be canonical: {version}")
    if tag is not None and tag != f"v{version}":
        raise ValueError(f"Tag {tag!r} does not match package version v{version}")
    return version


def run(*command: str) -> None:
    subprocess.run([sys.executable, *command], cwd=ROOT, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("install", "test", "build", "check", "set-version"))
    parser.add_argument("--package", choices=PACKAGES)
    parser.add_argument("--tag")
    parser.add_argument("--version")
    parser.add_argument("--outdir", type=Path, help="Build output directory, relative to the root")
    args = parser.parse_args()
    selected = (args.package,) if args.package else PACKAGES

    try:
        if args.command == "set-version":
            if not args.version or str(Version(args.version)) != args.version:
                parser.error("--version must be a canonical Python package version")
            files = [version_file(package) for package in PACKAGES]
            for path in files:
                path.write_text(f'__version__ = "{args.version}"\n', encoding="utf-8")
            print(f"Set all package versions to {args.version}")
            return
        print(f"Version: {check_versions(args.tag)}", flush=True)
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f"{error}\n")

    if args.command == "install":
        run("-m", "pip", "install", "-r", "requirements-dev.txt")
        command = ["-m", "pip", "install", "-c", "security/constraints.txt"]
        for package in selected:
            command.extend(("-e", f"packages/{package}"))
        run(*command)
        run("-m", "pip", "check")
    elif args.command == "test":
        paths = ["tests", *(f"packages/{package}" for package in selected)]
        run("-m", "pytest", *paths)
    elif args.command == "build":
        options = ("--outdir", str(args.outdir)) if args.outdir else ()
        for package in selected:
            run("-m", "build", *options, f"packages/{package}")


if __name__ == "__main__":
    main()
