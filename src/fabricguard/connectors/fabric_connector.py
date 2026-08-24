"""Interface stub for a future read-only Microsoft Fabric connector.

Nothing in this module performs a network call, reads a credential or imports an
HTTP client. It exists so the shape of the future integration is settled and
reviewable now, while the engine is validated against synthetic data.

Planned scope, when this milestone is reached
---------------------------------------------
The connector would issue ``GET`` requests only, against documented public REST
surfaces, and map their responses onto the domain model:

* list workspaces the identity can see
* list reports and semantic models per workspace
* read each item's Git sync status to fill ``git_path``, ``git_commit`` and the
  committed definition hash
* read deployment-pipeline stage comparisons to fill ``last_deployed_at``

Explicit non-goals, permanently
-------------------------------
* No ``POST``, ``PATCH``, ``PUT`` or ``DELETE``. Not to publish, not to deploy,
  not to update a Git connection, not to trigger a refresh.
* No download of item *definitions*. FabricGuard compares hashes supplied by the
  platform. Report layouts, DAX and M queries never enter the tool, so they can
  never leak out of it.
* No storage of tokens. Authentication would use a short-lived token obtained by
  the host application; the connector receives it as a parameter and never
  writes it to disk, to the database, to a log or to an export.

Least privilege
---------------
The intended application registration is read-only and tenant-scoped to the
workspaces the customer explicitly grants. A deployment that cannot enumerate a
workspace must report reduced coverage rather than fail open and score the
missing artifacts as absent.
"""

from __future__ import annotations

from fabricguard.connectors.base import Connector, ConnectorNotAvailableError
from fabricguard.domain.enums import ScanMode
from fabricguard.domain.models import TenantSnapshot

__all__ = ["FabricConnector"]


class FabricConnector(Connector):
    """Placeholder for the read-only Fabric REST connector.

    Constructing this class is harmless; calling :meth:`collect` raises. Failing
    at collection rather than at construction lets the UI list the mode, explain
    that it is not available yet, and never silently substitute demo data.
    """

    def __init__(self, workspace_ids: tuple[str, ...] = ()) -> None:
        self._workspace_ids = workspace_ids

    @property
    def mode(self) -> ScanMode:
        return ScanMode.FABRIC

    @property
    def description(self) -> str:
        return "Microsoft Fabric REST (read-only) - interface defined, not implemented"

    @property
    def workspace_ids(self) -> tuple[str, ...]:
        """Workspaces a future implementation would be scoped to."""
        return self._workspace_ids

    def collect(self) -> TenantSnapshot:
        """Always raises: no live tenant is contacted in this milestone."""
        raise ConnectorNotAvailableError(
            ScanMode.FABRIC,
            "This milestone is a clean-room offline demonstration. A read-only Fabric "
            "connector is planned only after the engine is validated against synthetic "
            "data, and would be exercised first in a personal test tenant. "
            "Use FABRICGUARD_MODE=demo.",
        )
