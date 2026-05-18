"""Category taxonomy loader."""

from __future__ import annotations

from importlib import import_module


def load_taxonomy(category: str):
    """Load taxonomy module by category name."""
    safe_category = category.strip().replace("-", "_") or "generic"
    module = import_module(f"taxonomy.{safe_category}")
    return module.PROBLEM_DOMAINS, module.CLUSTER_LABELS, module.DEFAULT_CLUSTER
