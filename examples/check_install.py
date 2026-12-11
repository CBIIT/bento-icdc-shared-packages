"""Run after installing the packages selected for your application."""

from importlib.metadata import PackageNotFoundError, version

for package in ("icdc-ui", "icdc-utils", "icdc-data", "icdc-ml"):
    try:
        print(f"{package}: {version(package)}")
    except PackageNotFoundError:
        print(f"{package}: not installed")
