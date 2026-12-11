"""Verify wheel metadata and import installed distributions outside the checkout."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import venv
import zipfile
from email.parser import BytesParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def wheel_identity(wheel: Path) -> tuple[str, str, str]:
    with zipfile.ZipFile(wheel) as archive:
        (metadata_name,) = (
            name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
        )
        metadata = BytesParser().parsebytes(archive.read(metadata_name))
        name = metadata["Name"]
        version = metadata["Version"]
        module = name.replace("-", "_")
        if f"{module}/py.typed" not in archive.namelist():
            raise ValueError(f"{wheel.name}: missing {module}/py.typed")
    return name, version, module


def verify_imports(python: Path, wheels: list[Path], cwd: Path) -> None:
    probe = """\
import importlib
import importlib.metadata
import json
import sys
import sysconfig
from pathlib import Path

roots = [Path(sysconfig.get_path(key)).resolve() for key in ("purelib", "platlib")]
for name, version, module in json.loads(sys.argv[1]):
    package = importlib.import_module(module)
    location = Path(package.__file__).resolve()
    if not any(location.is_relative_to(root) for root in roots):
        raise RuntimeError(f"{module} imported from outside the environment: {location}")
    if package.__version__ != version or importlib.metadata.version(name) != version:
        raise RuntimeError(f"Version mismatch for {name}")
    print(name, version)
"""
    identities = json.dumps([wheel_identity(wheel) for wheel in wheels])
    subprocess.run([str(python), "-I", "-c", probe, identities], cwd=cwd, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheels", nargs="+", type=Path)
    parser.add_argument("--python", type=Path, help="Interpreter with the wheels already installed")
    args = parser.parse_args()
    wheels = [wheel.resolve() for wheel in args.wheels]
    with tempfile.TemporaryDirectory(prefix="icdc-wheel-") as directory:
        root = Path(directory)
        if args.python:
            verify_imports(args.python.absolute(), wheels, root)
            return
        environment = root / "venv"
        venv.EnvBuilder(with_pip=True).create(environment)
        executable = "Scripts/python.exe" if os.name == "nt" else "bin/python"
        python = environment / executable
        subprocess.run(
            [
                str(python), "-m", "pip", "install", "-c", str(ROOT / "security/constraints.txt"),
                *(str(wheel) for wheel in wheels),
            ],
            cwd=root,
            check=True,
        )
        verify_imports(python, wheels, root)


if __name__ == "__main__":
    main()
