"""Explicit binary overrides are checked before any work starts."""

from __future__ import annotations

import os

from mathfax_agent.sandbox import lean_worker, rust_worker


def check_overrides() -> None:
    """Raise ToolchainError when a configured checker binary does not work, instead of failing part way."""
    if os.environ.get("MATHFAX_CORE_CLI"):
        rust_worker.find_binary()
    if os.environ.get("MATHFAX_LEAN"):
        lean_worker.find_lean()
