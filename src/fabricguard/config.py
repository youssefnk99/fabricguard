"""Application settings.

Settings are read from the process environment with documented defaults, so the
demo runs on a clean machine with no ``.env`` file at all. Nothing here reads or
holds a credential: the MVP has no authenticated code path to give one to.

``pydantic-settings`` is deliberately not a dependency. The surface is small
enough that a plain reader keeps the dependency list identical to the spec.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from fabricguard import PRODUCT_VERSION, RULE_CATALOG_VERSION
from fabricguard.domain.enums import ScanMode

__all__ = ["AppSettings", "load_settings", "project_root"]

_ENV_PREFIX = "FABRICGUARD_"

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def project_root() -> Path:
    """Absolute path of the repository root.

    ``config.py`` lives at ``<root>/src/fabricguard/config.py``, so the root is
    three parents up. Resolving from the module rather than the working directory
    means ``streamlit run app.py`` and ``pytest`` agree on where ``data/`` is.
    """
    return Path(__file__).resolve().parents[2]


class AppSettings(BaseModel):
    """Runtime configuration for one FabricGuard process."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: ScanMode = ScanMode.DEMO
    """Only ``DEMO`` is implemented. Other modes raise at connector construction."""

    demo_fixture: Path = Field(default_factory=lambda: project_root() / "data" / "demo_tenant.json")
    expected_findings_contract: Path = Field(
        default_factory=lambda: project_root() / "data" / "demo_expected_findings.json"
    )
    db_path: Path = Field(default_factory=lambda: project_root() / "var" / "fabricguard.db")

    environment_order: tuple[str, ...] = ("DEV", "TEST", "PROD")
    """Environments a complete artifact is expected to reach, in promotion order."""

    stale_deployment_days: int = Field(default=180, ge=1)
    """Age above which a deployment is reported as stale by FG-008."""

    similarity_threshold: float = Field(default=0.88, ge=0.0, le=1.0)
    """Ratio above which two names are *proposed* as a candidate match.

    Crossing this threshold never merges anything. It only asks a human to look.
    """

    ai_enabled: bool = False
    """Enables the narrative layer. The only provider shipped is offline."""

    product_version: str = PRODUCT_VERSION
    rule_catalog_version: str = RULE_CATALOG_VERSION

    @field_validator("environment_order")
    @classmethod
    def _non_empty_unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            msg = "environment_order must contain at least one environment"
            raise ValueError(msg)
        if len(set(value)) != len(value):
            msg = f"environment_order contains duplicates: {value!r}"
            raise ValueError(msg)
        return value

    @property
    def is_demo(self) -> bool:
        """Whether this process runs entirely against the local fixture."""
        return self.mode is ScanMode.DEMO


def _read(name: str, default: str | None = None) -> str | None:
    raw = os.environ.get(f"{_ENV_PREFIX}{name}")
    if raw is None:
        return default
    stripped = raw.strip()
    return stripped or default


def _read_bool(name: str, default: bool) -> bool:
    raw = _read(name)
    if raw is None:
        return default
    lowered = raw.lower()
    if lowered in _TRUE_VALUES:
        return True
    if lowered in _FALSE_VALUES:
        return False
    msg = f"{_ENV_PREFIX}{name} must be a boolean, got {raw!r}"
    raise ValueError(msg)


def _read_int(name: str, default: int) -> int:
    raw = _read(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        msg = f"{_ENV_PREFIX}{name} must be an integer, got {raw!r}"
        raise ValueError(msg) from exc


def _read_float(name: str, default: float) -> float:
    raw = _read(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        msg = f"{_ENV_PREFIX}{name} must be a number, got {raw!r}"
        raise ValueError(msg) from exc


def _read_path(name: str, default: Path) -> Path:
    raw = _read(name)
    if raw is None:
        return default
    candidate = Path(raw).expanduser()
    return candidate if candidate.is_absolute() else project_root() / candidate


def load_settings() -> AppSettings:
    """Build settings from the environment, falling back to documented defaults."""
    root = project_root()
    mode_raw = (_read("MODE") or ScanMode.DEMO.value).lower()
    try:
        mode = ScanMode(mode_raw)
    except ValueError as exc:
        allowed = ", ".join(member.value for member in ScanMode)
        msg = f"{_ENV_PREFIX}MODE must be one of: {allowed}. Got {mode_raw!r}"
        raise ValueError(msg) from exc

    order_raw = _read("ENVIRONMENT_ORDER")
    order = (
        tuple(token.strip() for token in order_raw.split(",") if token.strip())
        if order_raw
        else ("DEV", "TEST", "PROD")
    )

    return AppSettings(
        mode=mode,
        demo_fixture=_read_path("DEMO_FIXTURE", root / "data" / "demo_tenant.json"),
        expected_findings_contract=_read_path(
            "EXPECTED_FINDINGS", root / "data" / "demo_expected_findings.json"
        ),
        db_path=_read_path("DB_PATH", root / "var" / "fabricguard.db"),
        environment_order=order,
        stale_deployment_days=_read_int("STALE_DEPLOYMENT_DAYS", 180),
        similarity_threshold=_read_float("SIMILARITY_THRESHOLD", 0.88),
        ai_enabled=_read_bool("AI_ENABLED", default=False),
    )
