"""Deliberator multi-agent deliberation engine.

Orchestrates competitive LLM agents through structured phases (review,
cross-review, revision, disputes, synthesis) using configurable game-theory
competition modes.
"""

__version__ = "0.4.0"

from typing import Any

__all__ = ["Deliberation", "Result", "classify", "validate"]


def __getattr__(name: str) -> Any:
    # The SDK names load engine.sdk (and through it the model SDKs) on first use, so a
    # process that only needs a submodule, such as each `deliberator gate hook` ruling,
    # does not pay about a second and tens of MB to import them.
    if name in __all__:
        from engine import sdk

        return getattr(sdk, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
