"""Deterministic puzzle generation and independent validation.

The public objects are loaded lazily so importing a puzzle submodule does not also
initialize the generator and its controller-level dependencies.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "PuzzleManifest",
    "PuzzleValidationError",
    "build_puzzle",
    "validate_puzzle",
]


def __getattr__(name: str) -> Any:
    if name == "build_puzzle":
        from agent_sql_holmes.puzzles.generator import build_puzzle

        return build_puzzle
    if name == "PuzzleManifest":
        from agent_sql_holmes.puzzles.models import PuzzleManifest

        return PuzzleManifest
    if name in {"PuzzleValidationError", "validate_puzzle"}:
        from agent_sql_holmes.puzzles.validator import (
            PuzzleValidationError,
            validate_puzzle,
        )

        return {
            "PuzzleValidationError": PuzzleValidationError,
            "validate_puzzle": validate_puzzle,
        }[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
