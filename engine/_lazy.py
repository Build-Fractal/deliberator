"""A module that is imported on first use.

The model SDKs (``anthropic``, ``openai``) take about a second and tens of MB to import. Every
``deliberator`` process imported them, including each ``deliberator gate hook`` ruling, which
never uses them. ``anthropic = lazy_module("anthropic")`` keeps ``anthropic.X`` working
everywhere (attribute access, ``except anthropic.APIError``, ``mock.patch`` of
``pkg.mod.anthropic.X``) and imports the SDK the first time an attribute is read.
"""

from __future__ import annotations

import importlib
from types import ModuleType
from typing import Any


class _LazyModule:
    __slots__ = ("_lazy_name",)

    def __init__(self, name: str) -> None:
        object.__setattr__(self, "_lazy_name", name)

    def _lazy_load(self) -> ModuleType:
        return importlib.import_module(object.__getattribute__(self, "_lazy_name"))

    def __getattr__(self, attr: str) -> Any:
        return getattr(self._lazy_load(), attr)

    # Writes go to the real module, so mock.patch on an attribute patches the SDK as before.
    def __setattr__(self, attr: str, value: Any) -> None:
        setattr(self._lazy_load(), attr, value)

    def __delattr__(self, attr: str) -> None:
        delattr(self._lazy_load(), attr)

    def __repr__(self) -> str:
        return f"<lazy module {object.__getattribute__(self, '_lazy_name')!r}>"


def lazy_module(name: str) -> Any:
    """A stand-in for ``import name`` that imports the module on first attribute access."""
    return _LazyModule(name)
