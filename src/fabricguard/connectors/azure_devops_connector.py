"""Interface stub for a future read-only Azure DevOps / Git connector.

Nothing in this module performs a network call, clones a repository, reads a
credential or imports an HTTP or Git client.

Planned scope, when this milestone is reached
---------------------------------------------
Where the Fabric connector answers *what is deployed*, this one answers *what is
committed*, so FG-005 can compare the two:

* resolve a repository, branch and folder to the PBIP items it contains
* record each item's path and the commit that last touched it
* compute a definition hash from the committed item

Explicit non-goals, permanently
-------------------------------
* No write of any kind: no commit, push, branch, tag, pull request or pipeline
  trigger. FabricGuard reports drift; a human resolves it.
* No retention of file contents. A hash is computed in memory and the content is
  discarded. Only the hash reaches the domain model, the database and exports.
* No storage of a PAT or an OAuth token. Credentials would arrive as short-lived
  parameters from the host application and never be persisted or logged.

Hashing contract
----------------
For FG-005 to be meaningful, the committed hash and the deployed hash must be
computed the same way over the same canonical form. Establishing and pinning that
canonicalisation - normalised line endings, stable key ordering, excluded
volatile metadata - is the first task of this milestone, before any comparison is
shown to a user. Until then, a mismatch would be indistinguishable from a
formatting difference, and the rule would generate noise instead of signal.
"""

from __future__ import annotations

from fabricguard.connectors.base import Connector, ConnectorNotAvailableError
from fabricguard.domain.enums import ScanMode
from fabricguard.domain.models import TenantSnapshot

__all__ = ["AzureDevOpsConnector"]


class AzureDevOpsConnector(Connector):
    """Placeholder for the read-only Azure DevOps repository connector."""

    def __init__(self, project: str = "", repository: str = "", branch: str = "main") -> None:
        self._project = project
        self._repository = repository
        self._branch = branch

    @property
    def mode(self) -> ScanMode:
        return ScanMode.AZURE_DEVOPS

    @property
    def description(self) -> str:
        return "Azure DevOps Git (read-only) - interface defined, not implemented"

    @property
    def target(self) -> str:
        """Human-readable description of what a future implementation would read."""
        if not self._project and not self._repository:
            return "(no repository configured)"
        return f"{self._project}/{self._repository}@{self._branch}"

    def collect(self) -> TenantSnapshot:
        """Always raises: no repository is contacted in this milestone."""
        raise ConnectorNotAvailableError(
            ScanMode.AZURE_DEVOPS,
            "This milestone is a clean-room offline demonstration. Git metadata in the "
            "demo comes from the synthetic fixture. Use FABRICGUARD_MODE=demo.",
        )
