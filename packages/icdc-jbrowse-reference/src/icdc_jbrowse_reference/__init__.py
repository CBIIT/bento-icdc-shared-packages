"""Collect BAM and VCF reference metadata for JBrowse."""

from ._version import __version__
from .reference_loader import index_references, load_reference_index

__all__ = ["__version__", "index_references", "load_reference_index"]
