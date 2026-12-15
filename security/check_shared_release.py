"""Validate version alignment and wheel contents for packages/."""

import argparse
import ast
import re
import tomllib
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


def read_packages():
    for manifest in sorted((ROOT / "packages").glob("*/pyproject.toml")):
        config = tomllib.loads(manifest.read_text(encoding="utf-8"))
        if config["project"]["name"] != manifest.parent.name:
            raise ValueError(f"{manifest}: distribution name must match its directory")
        hatch = config["tool"]["hatch"]
        version_path = manifest.parent / hatch["version"]["path"]
        tree = ast.parse(version_path.read_text(encoding="utf-8"), filename=str(version_path))
        version, = (
            ast.literal_eval(node.value)
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "__version__"
                for target in node.targets
            )
        )
        yield manifest.parent, version, hatch["build"]["targets"]["wheel"]["packages"]


def verify_artifacts(package, version, source_dirs, output):
    distributions = output / package.name
    wheels = list(distributions.glob("*.whl"))
    sdists = list(distributions.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise ValueError(f"{distributions}: expected one wheel and one source distribution")
    with ZipFile(wheels[0]) as wheel:
        names = set(wheel.namelist())
        metadata_path, = (name for name in names if name.endswith(".dist-info/METADATA"))
        metadata = BytesParser().parsebytes(wheel.read(metadata_path))
        if metadata["Name"] != package.name or metadata["Version"] != version:
            raise ValueError(f"{wheels[0]}: wheel name or version does not match the source")

        for source_dir in source_dirs:
            source = package / source_dir
            expected = {
                path.relative_to(source.parent).as_posix()
                for path in source.rglob("*")
                if path.is_file() and path.suffix in {".py", ".js", ".css", ".html", ".json"}
            }
            if not expected:
                raise ValueError(f"{source}: no source files found")
            missing = expected - names
            if missing:
                raise ValueError(f"{wheels[0]}: missing {', '.join(sorted(missing))}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="Shared release tag in vX.Y.Z form")
    parser.add_argument(
        "--artifacts", type=Path, help="Directory containing per-package build outputs"
    )
    args = parser.parse_args()
    if args.tag and not re.fullmatch(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", args.tag):
        parser.error("--tag must have the form vX.Y.Z")

    try:
        packages = list(read_packages())
        if not packages:
            raise ValueError("No Python distributions found under packages/")
        version = args.tag[1:] if args.tag else packages[0][1]
        for package, source_version, source_dirs in packages:
            if source_version != version:
                raise ValueError(
                    f"{package.name}: source version {source_version} differs from {version}"
                )
            if args.artifacts:
                verify_artifacts(package, version, source_dirs, args.artifacts)
            print(f"{package.name} {source_version}")
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
