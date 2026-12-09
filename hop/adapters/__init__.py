"""Built-in adapters. OWNER: module A. Importing this package registers all of them.

Each adapter lives in its own module owned by exactly one module owner (see CONTRIBUTING.md).
"""

from hop.adapters import claude, codex, gemini, opencode  # noqa: F401
from hop.adapters.base import (
    Adapter,
    BaseAdapter,
    SessionNotFound,
    adapter_names,
    all_adapters,
    get_adapter,
    register,
)

__all__ = [
    "Adapter",
    "BaseAdapter",
    "SessionNotFound",
    "adapter_names",
    "all_adapters",
    "get_adapter",
    "register",
]
