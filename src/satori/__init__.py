"""Canonical Satori package namespace.

The implementation is being migrated incrementally from the historical
satory source directory. This bridge exposes the same modules under satori.*.
"""

from importlib import import_module

_legacy_package = import_module("satory")
__path__ = list(_legacy_package.__path__)
__version__ = "0.1.0"
