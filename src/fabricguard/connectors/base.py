"""The connector boundary.

A connector's entire job is to return a :class:`TenantSnapshot`. Everything above
it - matching, rules, scoring, exports - is written against that one type and has
no idea whether the metadata came from a JSON fixture, a REST API or a Git tree.
That is what lets the real connectors arrive in a later milestone without a single
change to the engine.

Two invariants hold for every implementation, present and future:

* **Read-only.** A connector exposes no create, update, delete, publish, commit or
  deploy operation. The protocol has no method that could carry one.
* **Metadata only.** Connectors return identifiers, names, timestamps and content
  *hashes*. They never return report layouts, DAX, M queries or query results, so
  business logic never enters the tool and can never leak out of it.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from fabricguard.domain.enums import ScanMode
from fabricguard.domain.models import TenantSnapshot

__all__ = ["Connector", "ConnectorNotAvailableError"]


class ConnectorNotAvailableError(RuntimeError):
    """Raised when a connector exists as an interface but not as an implementation.

    This is a deliberate, informative failure rather than a silent fallback to demo
    data. A caller that asked for a live tenant must never be handed synthetic
    artifacts and told they are real.
    """

    def __init__(self, mode: ScanMode, detail: str) -> None:
        super().__init__(
            f"The '{mode.value}' connector is not implemented in this milestone. {detail}"
        )
        self.mode = mode


class Connector(ABC):
    """Read-only source of artifact metadata for one organization."""

    @property
    @abstractmethod
    def mode(self) -> ScanMode:
        """Which scan mode this connector serves."""
        raise NotImplementedError

    @property
    @abstractmethod
    def description(self) -> str:
        """One line describing the source, shown in the UI and in exports."""
        raise NotImplementedError

    @abstractmethod
    def collect(self) -> TenantSnapshot:
        """Return a complete, immutable snapshot of the observable metadata."""
        raise NotImplementedError
