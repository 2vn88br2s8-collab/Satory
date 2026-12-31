"""Compatibility namespace that aliases historical imports to canonical Satori modules."""
from __future__ import annotations

from importlib import import_module, util
from importlib.abc import Loader, MetaPathFinder
import sys

_canonical = import_module("satori")
__path__ = list(_canonical.__path__)
__version__ = _canonical.__version__


class _CanonicalAliasLoader(Loader):
    """Return the canonical module object for a historical import path."""

    def create_module(self, spec):
        canonical_name = "satori" + spec.name[len("satory"):]
        return import_module(canonical_name)

    def exec_module(self, module):
        # create_module already returned the fully initialized canonical module.
        return None


class _CanonicalAliasFinder(MetaPathFinder):
    """Prevent duplicate module identities across satori.* and satory.* imports."""

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith("satory."):
            return None
        canonical_name = "satori" + fullname[len("satory"):]
        canonical = import_module(canonical_name)
        return util.spec_from_loader(
            fullname,
            _CanonicalAliasLoader(),
            is_package=hasattr(canonical, "__path__"),
        )


if not any(isinstance(finder, _CanonicalAliasFinder) for finder in sys.meta_path):
    sys.meta_path.insert(0, _CanonicalAliasFinder())
