"""Check the installed package's public version against distribution metadata."""

from importlib.metadata import version

import icdc_ml


def test_public_version_matches_installed_metadata():
    assert icdc_ml.__version__ == version("icdc-ml")
