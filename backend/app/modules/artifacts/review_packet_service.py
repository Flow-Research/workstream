"""ART-owned reviewer packet membership resolution and authorized byte streaming."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.interfaces.artifacts import ArtifactByteRange, ArtifactStore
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
                      ON b.entity_type = 'submission'
                     AND b.entity_id = s.id
                     AND b.project_id = :project_id
                     AND b.logical_role = 'submission_bundle_original'
                     AND b.content_id = s.artifact_content_id
                    JOIN public.artifact_contents c ON c.id = b.content_id
                    WHERE s.id = :submission_id
                      AND s.task_id = :task_id
                      AND s.task_assignment_id = :task_assignment_id
                      AND s.version = :submission_version
                    ORDER BY b.created_at ASC, b.id ASC
                    LIMIT 1
                    """
                ),
                {
                    "project_id": str(request.project_id),
                    "submission_id": str(request.submission_id),
                    "task_id": str(request.task_id),
                    "task_assignment_id": str(request.task_assignment_id),
                    "submission_version": request.submission_version,
                },
            )
        ).mappings().first()
        if sub_row is None or sub_row["media_type"] != "application/zip":
            raise ReviewPacketMembershipUnavailable("submission packet binding unavailable")

        guide_rows = (
            await self._session.execute(
                text(
                    """
                    SELECT
                        si.id AS source_item_id,
                        si.item_order,
                        si.source_label,
                        si.media_type,
                        gi.id AS ingest_id,
                        gi.artifact_binding_id AS binding_id,
                        b.logical_role
                    FROM public.guide_source_snapshot_items si
                    JOIN public.guide_artifact_ingests gi
                      ON gi.source_item_id = si.id
                     AND gi.project_id = :project_id
                     AND gi.guide_id = :guide_id
                     AND gi.source_snapshot_id = :snapshot_id
                     AND gi.status = 'committed'
                    JOIN public.artifact_bindings b
                      ON b.id = gi.artifact_binding_id
                     AND b.project_id = :project_id
                     AND b.logical_role = 'guide_source_original'
                    WHERE si.source_snapshot_id = :snapshot_id
                    ORDER BY si.item_order ASC, si.id ASC
                    """
                ),
                {
                    "project_id": str(request.project_id),
                    "guide_id": str(request.guide_id),
                    "snapshot_id": str(request.guide_source_snapshot_id),
                },
            )
        ).mappings().all()

        expected_item_count = await self._session.scalar(
            text(
                "SELECT count(*) FROM public.guide_source_snapshot_items "
                "WHERE source_snapshot_id = :snapshot_id"
            ),
            {"snapshot_id": str(request.guide_source_snapshot_id)},
        )
        if not guide_rows or len(guide_rows) != expected_item_count:
            raise ReviewPacketMembershipUnavailable("guide original packet members incomplete")

        return ReviewPacketMembership(
            request=request,
            submission=ReviewSubmissionMember(
                binding_id=UUID(str(sub_row["binding_id"])),
                logical_role="submission_bundle_original",
                media_type="application/zip",
            ),
            guide_documents=tuple(
                ReviewGuideMember(
                    source_item_id=UUID(str(row["source_item_id"])),
                    ingest_id=UUID(str(row["ingest_id"])),
                    binding_id=UUID(str(row["binding_id"])),
                    item_order=row["item_order"],
                    source_label=row["source_label"],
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
                    r.storage_key,
                    r.status AS replica_status
                FROM public.artifact_bindings b
                JOIN public.artifact_contents c ON c.id = b.content_id
                JOIN public.artifact_replicas r
                  ON r.content_id = c.id
                 AND r.status = 'verified'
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
    storage_key = str(row["storage_key"])
    media_type = str(row["media_type"])

    if range_header is not None:
        start, end = parse_single_byte_range(range_header, total_bytes)
        byte_range = ArtifactByteRange(start=start, end=end)
        is_partial = True
    else:
        start, end = 0, total_bytes - 1
        byte_range = None
        is_partial = False

    try:
        opened = await store.open(storage_key, byte_range=byte_range)
    except Exception as exc:
        raise ReviewPacketBytesUnavailable("artifact store stream unavailable") from exc

    async def _stream() -> AsyncIterator[bytes]:
        async with opened as handle:
            async for chunk in handle:
                yield chunk

    return PacketByteStream(
        chunks=_stream(),
        total_bytes=total_bytes,
        start=start,
        end=end,
        is_partial=is_partial,
        media_type=media_type,
    )
