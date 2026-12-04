"""Typed boundary for the hidden external checker execution service."""

from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import AsyncGenerator, AsyncIterator
import re
from typing import Literal, Protocol

from workstream_external_services import ExternalServiceAdapter
from app.modules.checkers.api.selected_pre_submit import (
    SelectedPreSubmitLeaseFacts, SelectedPreSubmitInvocationResult,
)
from app.modules.checkers.api.forge_locator import ExternalCheckerForgeLocator
from app.modules.checkers.api.external import (
    ExternalCheckerExecutionRequest,
    ExternalCheckerExecutionResult,
    Identifier,
    Sha256,
)


MAXIMUM_PRE_SOURCE_CHUNK_BYTES = 64 * 1024


_REPOSITORY = re.compile(
    r"[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?(?::[0-9]+)?"
    r"(?:/[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?)*"
)


class ExternalCheckerExecutionOutcomeUnknown(RuntimeError):
    """A possibly invoked POST/locator lacks an authoritative terminal response."""

    def __init__(self) -> None:
        super().__init__("checker_execution_outcome_unknown")


@dataclass(frozen=True, slots=True)
class ExternalCheckerMaterialGrant:
    """Opaque callback-scoped ART capability; never a filesystem path."""

    grant_id: Identifier
    binding_digest: Sha256
    source: ExternalCheckerMaterialSource = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        """Reject path-like identifiers and malformed binding digests."""
        if (
            re.fullmatch(r"extract_[0-9a-f]{32}", self.grant_id) is None
            or re.fullmatch(r"sha256:[0-9a-f]{64}", self.binding_digest) is None
        ):
            raise ValueError("external checker material grant is invalid")


class ExternalCheckerMaterialFile(Protocol):
    """One immutable file descriptor supplied by ART without a host path."""

    relative_path: str
    byte_count: int
    sha256: Sha256
    executable: bool


class ExternalCheckerMaterialSource(Protocol):
    """Callback-scoped export of one manifest-bound material grant."""

    manifest: bytes
    files: tuple[ExternalCheckerMaterialFile, ...]

    def open_file(self, item: ExternalCheckerMaterialFile) -> AsyncIterator[bytes]:
        """Yield the exact sealed member in bounded nonempty chunks."""


@dataclass(frozen=True, slots=True)
class ExternalCheckerModelGrant:
    """Opaque invocation relay selector, never sufficient authority to spend."""

    grant_id: str = field(repr=False)
    binding_digest: Sha256

    def __post_init__(self) -> None:
        """Keep the private relay identity closed and bound to one request."""
        if (
            type(self.grant_id) is not str
            or re.fullmatch(r"model_[0-9a-f]{32}", self.grant_id) is None
            or type(self.binding_digest) is not str
            or re.fullmatch(r"sha256:[0-9a-f]{64}", self.binding_digest) is None
        ):
            raise ValueError("external checker model grant is invalid")


@dataclass(frozen=True, slots=True)
class ExternalCheckerIsolationReceipt:
    """Observed service-owned image and sandbox identity for one execution."""

    repository: str
    platform_manifest_digest: Sha256
    platform_manifest_media_type: str
    platform_manifest_byte_count: int
    operating_system: str
    architecture: str
    config_image_id: Sha256
    runtime: str
    isolation_mode: str
    sandbox_uid: int
    sandbox_gid: int

    def __post_init__(self) -> None:
        """Keep image identity and sandbox vocabulary closed and bounded."""
        if (
            len(self.repository) > 255
            or _REPOSITORY.fullmatch(self.repository) is None
            or re.fullmatch(r"sha256:[0-9a-f]{64}", self.platform_manifest_digest) is None
            or self.platform_manifest_media_type
            not in {
                "application/vnd.oci.image.manifest.v1+json",
                "application/vnd.docker.distribution.manifest.v2+json",
            }
            or type(self.platform_manifest_byte_count) is not int
            or not 0 < self.platform_manifest_byte_count <= 10 * 1024 * 1024
            or re.fullmatch(r"sha256:[0-9a-f]{64}", self.config_image_id) is None
            or re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,31}", self.operating_system) is None
            or re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,31}", self.architecture) is None
            or (self.runtime, self.isolation_mode)
            not in {("runsc", "gvisor"), ("runc", "docker-dev"), ("smolvm", "smol-microvm")}
            or type(self.sandbox_uid) is not int
            or type(self.sandbox_gid) is not int
            or self.sandbox_uid <= 0
            or self.sandbox_gid <= 0
        ):
            raise ValueError("external checker isolation receipt is invalid")


@dataclass(frozen=True, slots=True)
class ExternalCheckerExecutionResponse:
    """Strict normalized result plus the service's bounded isolation receipt."""

    result: ExternalCheckerExecutionResult
    isolation: ExternalCheckerIsolationReceipt | None


@dataclass(frozen=True, slots=True)
class ExternalCheckerForgeLocatorResponse:
    """Image selector or infrastructure failure; never a completed work verdict."""

    result: ExternalCheckerForgeLocator | ExternalCheckerExecutionResult
    isolation: ExternalCheckerIsolationReceipt | None


@dataclass(frozen=True, slots=True)
class ExternalCheckerServiceHealth:
    """Validated readiness facts returned by the trusted node service."""

    operating_system: str
    architecture: str
    runtime: str
    isolation_mode: str
    cached_platform_manifests: int
    sandbox_uid: int
    sandbox_gid: int

    def __post_init__(self) -> None:
        """Reject open vocabulary and empty-cache readiness claims."""
        if (
            re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,31}", self.operating_system) is None
            or re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,31}", self.architecture) is None
            or (self.runtime, self.isolation_mode)
            not in {("runsc", "gvisor"), ("runc", "docker-dev"), ("smolvm", "smol-microvm")}
            or type(self.cached_platform_manifests) is not int
            or self.cached_platform_manifests <= 0
            or type(self.sandbox_uid) is not int
            or type(self.sandbox_gid) is not int
            or self.sandbox_uid <= 0
            or self.sandbox_gid <= 0
        ):
            raise ValueError("external checker service health is invalid")


class ExternalPreSubmitSourceGrant(Protocol):
    """ART-issued expiring read authority, separate from durable request identity.

    The issuer must consume the exact committed lease and authorize the immutable
    source generation before returning this process-local capability. Reads stay
    in the issuing foreground task; the capability cannot be delegated to a
    detached task beyond that callback lifetime.
    """

    def open_source(self, *, lease: SelectedPreSubmitLeaseFacts) -> AsyncGenerator[bytes, None]:
        """Yield nonempty chunks up to MAXIMUM_PRE_SOURCE_CHUNK_BYTES outside DB roots."""


class ExternalCheckerExecutionAdapter(ExternalServiceAdapter, Protocol):
    """Execute one normalized request through the trusted checker service."""

    @property
    def pre_runtime_provider(self) -> Literal["smolvm", "managed"]:
        """Factory-owned expected PRE evidence family; never taken from a response."""
        ...

    async def execute_pre(
        self, lease: SelectedPreSubmitLeaseFacts, grant: ExternalPreSubmitSourceGrant,
    ) -> SelectedPreSubmitInvocationResult:
        """Run source verification, defaults and selected project in one session."""

    async def locate_forge_change(
        self,
        request: ExternalCheckerExecutionRequest,
        grant: ExternalCheckerMaterialGrant,
    ) -> ExternalCheckerForgeLocatorResponse:
        """Read a project-owned selector or raise if invocation custody is unresolved."""
        ...

    async def execute(
        self,
        request: ExternalCheckerExecutionRequest,
        grant: ExternalCheckerMaterialGrant,
        *,
        model_grant: ExternalCheckerModelGrant | None = None,
    ) -> ExternalCheckerExecutionResponse:
        """Return a request-bound result or report invocation custody as unresolved."""

    async def health(self) -> ExternalCheckerServiceHealth:
        """Return current runtime and cache readiness from the service."""


@dataclass(frozen=True, slots=True)
class RunnerCachedImage:
    """One digest-pinned checker image currently cached on a healthy runner."""

    platform_manifest_digest: str
    config_image_id: str


@dataclass(frozen=True, slots=True)
class RunnerInventorySnapshot:
    """Live cached checker image inventory observed from healthy runner nodes."""

    operating_system: str
    architecture: str
    runtime: str
    isolation_mode: str
    healthy_runners: int
    images: tuple[RunnerCachedImage, ...]

    @property
    def digests(self) -> frozenset[str]:
        """Return the set of cached platform manifest digests."""
        return frozenset(image.platform_manifest_digest for image in self.images)


class ExternalCheckerRunnerInventoryPort(Protocol):
    """Read-only probe of cached checker images across configured runner nodes."""

    async def runner_inventory(self) -> RunnerInventorySnapshot:
        """Return live cached image digests or raise ExternalServiceUnavailableError."""


__all__ = (
    "ExternalCheckerExecutionAdapter",
    "ExternalCheckerRunnerInventoryPort",
    "ExternalPreSubmitSourceGrant",
    "MAXIMUM_PRE_SOURCE_CHUNK_BYTES",
    "RunnerCachedImage",
    "RunnerInventorySnapshot",
    "ExternalCheckerExecutionOutcomeUnknown",
    "ExternalCheckerExecutionResponse",
    "ExternalCheckerIsolationReceipt",
    "ExternalCheckerMaterialGrant",
    "ExternalCheckerMaterialSource",
    "ExternalCheckerModelGrant",
    "ExternalCheckerServiceHealth",
)
