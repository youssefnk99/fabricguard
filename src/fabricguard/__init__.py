"""FabricGuard - read-only release intelligence for Power BI / Microsoft Fabric.

FabricGuard collects metadata from several environments, matches artifacts across
them with explainable evidence, applies a deterministic rule catalog and produces
an auditable release-readiness verdict.

This milestone is a clean-room, fully synthetic, offline demonstration. It performs
no network call and no write operation against any Microsoft or Git service.
"""

from __future__ import annotations

__all__ = ["PRODUCT_NAME", "PRODUCT_VERSION", "RULE_CATALOG_VERSION"]

PRODUCT_NAME = "FabricGuard"
PRODUCT_VERSION = "0.1.0"

#: Bumped whenever a rule is added, removed, or its penalty/condition changes.
#: Every export and every persisted run records this value so that a historical
#: verdict can always be re-read against the catalog that produced it.
RULE_CATALOG_VERSION = "1.0.0"
