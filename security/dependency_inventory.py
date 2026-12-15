"""Resolve audit inputs from built wheels and export installed third-party pins."""

import argparse
import json
import re
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile


def normalize(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def read_wheels(directory):
    packages = {}
    for path in sorted(directory.glob("*.whl")):
        with ZipFile(path) as wheel:
            (metadata_path,) = (
                name for name in wheel.namelist() if name.endswith(".dist-info/METADATA")
            )
            metadata = BytesParser().parsebytes(wheel.read(metadata_path))
        name = normalize(metadata["Name"])
        if name in packages:
            raise ValueError(f"Multiple wheels for {name}")
        extras = {normalize(extra) for extra in metadata.get_all("Provides-Extra", [])}
        packages[name] = (path.resolve(), extras)
    if not packages:
        raise ValueError(f"No wheels found in {directory}")
    return packages


def build_inputs(packages, extras_path):
    requested = {name: set() for name in packages}
    for line in extras_path.read_text(encoding="utf-8").splitlines():
        item = line.partition("#")[0].strip()
        if not item:
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)\[([A-Za-z0-9_.-]+)\]", item)
        if not match:
            raise ValueError(f"Expected package[extra] in {extras_path}, got {item!r}")
        name, extra = map(normalize, match.groups())
        if name not in packages or extra not in packages[name][1]:
            raise ValueError(f"Unknown extra {item!r} in the built wheels")
        requested[name].add(extra)

    for name, (path, _) in packages.items():
        extras = sorted(requested[name])
        suffix = "[" + ",".join(extras) + "]" if extras else ""
        print(f"{name}{suffix} @ {path.as_uri()}")


def export_pins(packages, inspection_path):
    inspection = json.loads(inspection_path.read_text(encoding="utf-8"))
    installed = {
        normalize(entry["metadata"]["name"]): entry["metadata"]["version"]
        for entry in inspection["installed"]
    }
    missing = packages.keys() - installed.keys()
    if missing:
        names = ", ".join(sorted(missing))
        raise ValueError(f"Expected repository packages were not installed: {names}")
    for name in sorted(installed.keys() - packages.keys()):
        print(f"{name}=={installed[name]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheels", type=Path)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--extras", type=Path)
    sources.add_argument("--inspection", type=Path, help="Output of pip inspect")
    args = parser.parse_args()
    try:
        packages = read_wheels(args.wheels)
        if args.extras:
            build_inputs(packages, args.extras)
        else:
            export_pins(packages, args.inspection)
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
