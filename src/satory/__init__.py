"""Compatibility namespace for historical satory imports."""

from importlib import import_module

_canonical = import_module("satori")
__path__ = list(_canonical.__path__)
__version__ = _canonical.__version__
