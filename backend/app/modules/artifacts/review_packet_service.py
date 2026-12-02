"""ART-owned reviewer packet membership resolution and authorized byte streaming."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.interfaces.artifacts import ArtifactByteRange, ArtifactStore
from app.modules.artifacts.api.submission_intake import (
    SealedSubmissionSource,
    SubmissionSourceLocation,
)
from app.modules.artifacts.api.review_packet import (
    ReviewGuideMember,
    ReviewPacketMembership,
    ReviewPacketMembershipRequest,
    ReviewPacketMembershipUnavailable,
    ReviewSubmissionMember,
)

_SINGLE_RANGE_RE = re.compile(r"^bytes=(\d+)-(\d+)$")


class ReviewPacketRangeInvalid(ValueError):
    """Malformed, multi-range, suffix-range, or out-of-bounds HTTP Range header."""


class ReviewPacketBytesUnavailable(RuntimeError):
    """Required artifact content or replica is unavailable or failed integrity."""


@dataclass(frozen=True, slots=True)
class PacketByteStream:
    """Bounded authorized byte stream for one exact packet member."""

    chunks: AsyncIterator[bytes]
    total_bytes: int
    start: int
    end: int
    is_partial: bool
    media_type: str

    @property
    def content_length(self) -> int:
        return (self.end - self.start) + 1

    @property
    def content_range(self) -> str:
        return f"bytes {self.start}-{self.end}/{self.total_bytes}"


def parse_single_byte_range(header: str, total_bytes: int) -> tuple[int, int]:
    """Parse a single strict HTTP Range: bytes=start-end header, clamping end to EOF-1."""
    if total_bytes <= 0:
        raise ReviewPacketRangeInvalid("empty artifact cannot satisfy range")
    match = _SINGLE_RANGE_RE.fullmatch(header.strip())
    if match is None:
        raise ReviewPacketRangeInvalid("only a single explicit bytes=start-end range is supported")
    start = int(match.group(1))
    end = int(match.group(2))
    if start < 0 or end < start or start >= total_bytes:
        raise ReviewPacketRangeInvalid("byte range is out of bounds")
    clamped_end = min(end, total_bytes - 1)
    return start, clamped_end


class ReviewPacketMembershipService:
    """Resolve immutable packet membership from committed ART + guide facts."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def resolve_membership(
        self, request: ReviewPacketMembershipRequest
    ) -> ReviewPacketMembership:
        """Verify complete submission ZIP binding and ordered guide originals."""
        sub_row = (
            await self._session.execute(
                text(
                    """
                    SELECT b.id AS binding_id, b.logical_role, c.media_type
                    FROM public.submissions s
                    JOIN public.artifact_bindings b
                      ON b.id = s.artifact_binding_id
                     AND b.project_id = :project_id
                     AND b.resource_type = 'submission'
                     AND b.resource_id = s.id::text
                     AND b.logical_role = 'submission_bundle_original'
                     AND b.content_id = s.artifact_content_id
                    JOIN public.artifact_contents c ON c.id = b.content_id
                    WHERE s.id = :submission_id
                      AND s.task_id = :task_id
                      AND s.version = :submission_version
                    LIMIT 1
                    """
                ),
                {
                    "project_id": str(request.project_id),
                    "submission_id": str(request.submission_id),
                    "task_id": str(request.task_id),
                    "submission_version": request.submission_version,
                },
            )
        ).mappings().first()
        if sub_row is None or sub_row["media_type"] != "application/zip":
            raise ReviewPacketMembershipUnavailable()

        guide_rows = (
            await self._session.execute(
                text(
                    """
                    SELECT
                        si.id AS source_item_id,
                        si.item_order,
                        si.media_type,
                        gi.id AS ingest_id
                    FROM public.guide_source_snapshots gs
                    JOIN public.guide_source_snapshot_items si
                      ON si.source_snapshot_id = gs.id
                    JOIN public.guide_source_artifact_ingests gi
                      ON gi.source_item_id = si.id
                    WHERE gs.id = :snapshot_id
                      AND gs.project_id = :project_id
                      AND gs.guide_id = :guide_id
                    ORDER BY si.item_order ASC, si.id ASC
                    """
                ),
                {
                    "project_id": str(request.project_id),
                    "guide_id": str(request.guide_id),
                    "snapshot_id": str(request.source_snapshot_id),
                },
            )
        ).mappings().all()

        expected_item_count = await self._session.scalar(
            text(
                "SELECT count(*) FROM public.guide_source_snapshot_items "
                "WHERE source_snapshot_id = :snapshot_id"
            ),
            {"snapshot_id": str(request.source_snapshot_id)},
        )
        if not guide_rows or len(guide_rows) != expected_item_count:
            raise ReviewPacketMembershipUnavailable()

        return ReviewPacketMembership(
            request=request,
            submission=ReviewSubmissionMember(
                binding_id=UUID(str(sub_row["binding_id"])),
                logical_role="submission_bundle_original",
                media_type="application/zip",
            ),
            guide_documents=tuple(
                ReviewGuideMember(
                    ingest_id=UUID(str(row["ingest_id"])),
                    source_item_id=UUID(str(row["source_item_id"])),
                    item_order=int(row["item_order"]),
                    logical_role="guide_source_original",
                    media_type=row["media_type"],
                )
                for row in guide_rows
            ),
        )


async def open_packet_member_stream(
    session: AsyncSession,
    store: ArtifactStore,
    *,
    project_id: UUID,
    binding_id: UUID,
    expected_logical_role: str,
    range_header: str | None = None,
) -> PacketByteStream:
    """Open an authorized byte stream for one verified packet member through ArtifactStore."""
    row = (
        await session.execute(
            text(
                """
                SELECT
                    c.byte_count,
                    c.media_type,
                    r.provider_object_ref,
                    r.source_operation_id,
                    op.namespace_id AS op_namespace_id,
                    op.namespace_fingerprint AS op_namespace_fingerprint,
                    op.provider_profile AS op_provider_profile,
                    op.provider_generation AS op_provider_generation,
                    op.raw_sha256 AS op_raw_sha256,
                    op.raw_byte_count AS op_raw_byte_count,
                    op.sealed_upload_fence AS op_sealed_upload_fence
                FROM public.artifact_bindings b
                JOIN public.artifact_contents c ON c.id = b.content_id
                JOIN public.artifact_replicas r
                  ON r.content_id = c.id
                 AND r.verification_state = 'verified'
                 AND r.availability_state = 'available'
                LEFT JOIN public.submission_intake_operations op
                  ON op.id = r.source_operation_id
                WHERE b.id = :binding_id
                  AND b.project_id = :project_id
                  AND b.logical_role = :logical_role
                ORDER BY r.created_at DESC, r.id DESC
                LIMIT 1
                """
            ),
            {
                "binding_id": str(binding_id),
                "project_id": str(project_id),
                "logical_role": expected_logical_role,
            },
        )
    ).mappings().first()
    if row is None or row["byte_count"] <= 0:
        raise ReviewPacketBytesUnavailable("packet artifact replica unavailable")

    total_bytes = int(row["byte_count"])
    provider_object_ref = str(row["provider_object_ref"])
    media_type = str(row["media_type"] or "application/octet-stream")

    if range_header is not None:
        start, end = parse_single_byte_range(range_header, total_bytes)
        byte_range = ArtifactByteRange(offset=start, length=(end - start) + 1)
        is_partial = True
    else:
        start, end = 0, total_bytes - 1
        byte_range = None
        is_partial = False

    if row["source_operation_id"] is not None:
        sealed_source = SealedSubmissionSource(
            location=SubmissionSourceLocation(
                operation_id=UUID(str(row["source_operation_id"])),
                namespace_id=str(row["op_namespace_id"]),
                namespace_fingerprint=str(row["op_namespace_fingerprint"]),
                provider_profile=str(row["op_provider_profile"]),
            ),
            provider_generation=str(row["op_provider_generation"]),
            raw_sha256=str(row["op_raw_sha256"]),
            raw_byte_count=int(row["op_raw_byte_count"]),
            sealed_upload_fence=int(row["op_sealed_upload_fence"]),
        )
        try:
            source_gen = store.open_source(sealed_source)
        except Exception as exc:
            raise ReviewPacketBytesUnavailable("artifact store stream unavailable") from exc

        async def _stream() -> AsyncIterator[bytes]:
            pos = 0
            try:
                async for chunk in source_gen:
                    chunk_end = pos + len(chunk) - 1
                    if chunk_end >= start and pos <= end:
                        slice_start = max(0, start - pos)
                        slice_end = min(len(chunk), end - pos + 1)
                        yield chunk[slice_start:slice_end]
                    pos += len(chunk)
                    if pos > end:
                        break
            finally:
                await source_gen.aclose()
    else:
        try:
            iterator = store.open(provider_object_ref, byte_range=byte_range)
        except Exception as exc:
            raise ReviewPacketBytesUnavailable("artifact store stream unavailable") from exc

        async def _stream() -> AsyncIterator[bytes]:
            async for chunk in iterator:
                yield chunk

    return PacketByteStream(
        chunks=_stream(),
        total_bytes=total_bytes,
        start=start,
        end=end,
        is_partial=is_partial,
        media_type=media_type,
    )
